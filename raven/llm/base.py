"""Спільні типи мовних моделей.

Внутрішній формат повідомлень — як в OpenAI Chat Completions. Виклики інструментів додатково
зберігають `extra_content`: Gemini вимагає повернути свій підпис міркувань разом із викликом.
"""

from __future__ import annotations

import ssl
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass(frozen=True)
class Text:
    value: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str
    extra: dict[str, Any] = field(default_factory=dict)

    def message(self) -> dict[str, Any]:
        value: dict[str, Any] = {"id": self.id, "type": "function",
                                 "function": {"name": self.name, "arguments": self.arguments or "{}"}}
        if self.extra:
            value["extra_content"] = self.extra
        return value


class LLMError(Exception):
    """`kind`: auth | limit | network | server | request | empty | cut | none.

    cut — потік закінчився без сигналу завершення: відповідь обірвана, хоча помилки не було.
    """

    def __init__(self, kind: str, message: str, retry_after: float = 0):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after


def ssl_context() -> ssl.SSLContext:
    """Сертифікати системи: працює за корпоративним проксі та з антивірусом."""
    try:
        import truststore

        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except Exception:
        return ssl.create_default_context()


def http_client(**options) -> httpx.AsyncClient:
    """Коротке очікування з'єднання й повтор: сервери інколи не завершують перше TLS-рукостискання.

    Повторюється лише встановлення з'єднання; надісланий запит двічі не піде.
    """
    options.setdefault("timeout", httpx.Timeout(30, connect=4))
    return httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(verify=ssl_context(), retries=2), **options)


def error_for(response: httpx.Response, name: str) -> LLMError:
    status = response.status_code
    if status in (401, 403):
        return LLMError("auth", f"{name}: ключ не прийнято або модель заборонена для нього.")
    if status == 429:
        try:
            wait = float(response.headers.get("retry-after", ""))
        except ValueError:
            wait = 60
        return LLMError("limit", f"{name}: вичерпано ліміт запитів.", min(max(wait, 5), 3600))
    if status >= 500:
        return LLMError("server", f"{name}: сервер тимчасово недоступний.")
    return LLMError("request", f"{name}: запит відхилено (HTTP {status}).")
