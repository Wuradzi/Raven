"""Вибір мовної моделі: основна, а коли вона недоступна — наступна з ключем."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from raven.llm.anthropic import Anthropic
from raven.llm.base import LLMError, Text, ToolCall, http_client
from raven.llm.openai_compat import OpenAICompatible
from raven.settings import Secrets, Settings

logger = logging.getLogger(__name__)
FIRST_EVENT_SECONDS = 6
LAST_EVENT_SECONDS = 15  # коли іншої моделі немає, чекаємо довше
MAX_WAIT = 20
COOLDOWN = {"auth": 600, "network": 5, "server": 45, "request": 30, "empty": 2, "cut": 0}
FIRST_FAILURE = 8  # разова затримка сервера: пропускаємо лише решту цього ходу, а не наступні репліки
TRANSIENT = {"server", "network", "empty", "cut"}  # перевантажений сервер варто спитати ще раз майже одразу


class Router:
    def __init__(self, settings: Callable[[], Settings], secrets: Secrets, client: httpx.AsyncClient | None = None):
        self._settings, self._secrets = settings, secrets
        self._client = client or http_client()
        self._blocked: dict[str, float] = {}
        self._transient: dict[str, bool] = {}
        self._failures: dict[str, int] = {}
        self.last_used = ""

    async def close(self) -> None:
        await self._client.aclose()

    def reset(self) -> None:
        """Після зміни ключа чи моделі не чекати, доки мине пауза."""
        self._blocked.clear()

    def provider(self, name: str, key: str | None = None):
        settings = self._settings()
        model = settings.llm_models.get(name, "")
        key = self._secrets.get(name) if key is None else key
        if name == "anthropic":
            return Anthropic(model, key, self._client)
        base = settings.ollama_url.rstrip("/") + "/v1" if name == "ollama" else ""
        return OpenAICompatible(name, model, key, self._client, base)

    def available(self) -> list[str]:
        settings = self._settings()
        return [name for name in settings.llm_order
                if settings.llm_models.get(name) and (name == "ollama" or self._secrets.get(name))]

    async def stream(self, messages: list[dict[str, Any]],
                     tools: list[dict[str, Any]],
                     allow_tools: bool = True) -> AsyncIterator[Text | ToolCall]:
        """Перемикає модель лише до першого фрагмента: почуте не можна «перевідповісти»."""
        names = self.available()
        if not names:
            raise LLMError("none", "Мовну модель ще не налаштовано. Додай ключ у налаштуваннях.")
        failure = LLMError("server", "Мовна модель не відповідає.")
        for attempt in range(2):
            now = time.monotonic()
            ready = [name for name in names if self._blocked.get(name, 0) <= now]
            for name in ready:
                provider = self.provider(name)
                events = provider.stream(messages, tools, allow_tools)
                try:
                    first = await self._first(provider, events, LAST_EVENT_SECONDS if name == ready[-1]
                                              else FIRST_EVENT_SECONDS)
                except LLMError as error:
                    await events.aclose()
                    failure = error
                    self._transient[name] = error.kind in TRANSIENT
                    self._failures[name] = self._failures.get(name, 0) + 1
                    pause = COOLDOWN.get(error.kind, 0)
                    if error.kind == "server" and self._failures[name] == 1:
                        pause = FIRST_FAILURE
                    self._blocked[name] = time.monotonic() + (error.retry_after or pause)
                    logger.info("provider %s failed: %s", name, error.kind)
                    continue
                self.last_used = name
                self._failures[name] = 0
                logger.info("provider %s first event %.2fs", name, time.monotonic() - now)
                try:
                    yield first
                    async for event in events:
                        yield event
                finally:
                    await events.aclose()
                return
            # Усі на паузі. Коротку паузу (хвилинний ліміт, перевантаження) краще перечекати, ніж відмовити.
            now = time.monotonic()
            waits = {name: 2 if self._transient.get(name) else self._blocked.get(name, 0) - now for name in names}
            if attempt or min(waits.values()) > MAX_WAIT:
                break
            await asyncio.sleep(max(1, min(waits.values())))
            for name in names:
                if self._transient.get(name):
                    self._blocked[name] = 0
        raise failure

    @staticmethod
    async def _first(provider, events, seconds: float) -> Text | ToolCall:
        try:
            return await asyncio.wait_for(anext(events), 60 if provider.name == "ollama" else seconds)
        except StopAsyncIteration:
            raise LLMError("empty", f"{provider.title}: порожня відповідь.") from None
        except TimeoutError:
            raise LLMError("server", f"{provider.title}: немає відповіді вчасно.") from None
