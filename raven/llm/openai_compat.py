"""Один клієнт для Gemini, Groq, OpenAI та Ollama: усі підтримують протокол Chat Completions."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from raven.llm.base import LLMError, Text, ToolCall, error_for

URLS = {"gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
        "groq": "https://api.groq.com/openai/v1", "openai": "https://api.openai.com/v1"}
TITLES = {"gemini": "Gemini", "groq": "Groq", "openai": "OpenAI", "ollama": "Ollama"}
# Gemini 3 відхиляє чужі виклики без підпису; це документований маркер для таких випадків.
FOREIGN_SIGNATURE = {"google": {"thought_signature": "skip_thought_signature_validator"}}


# Безкоштовний Groq приймає 8000 токенів на хвилину: довгі результати інструментів туди не влазять.
MAX_CHARACTERS = {"groq": 7000}
# Мала модель забуває початок довгої інструкції, тому головне повторюємо наприкінці.
REMINDER = {"groq": "Нагадування: ти «він»: «зробив», «зберіг», «готовий». Звертайся на «ти», відповідай одним-трьома "
                    "короткими реченнями, які приємно слухати. Без списків, нумерації, зірочок і таблиць; код — лише "
                    "коли просять. Після виконаної дії просто скажи, що зроблено. Не закінчуй пропозицією допомоги."}
EXPLAINED = {"at", "change", "muted"}


def fit(messages: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Спершу скорочує результати інструментів, потім відкидає найстаріші репліки."""
    size = sum(len(message.get("content") or "") for message in messages)
    if size <= limit:
        return messages
    results = [message for message in messages if message["role"] == "tool"]
    if results:
        rest = size - sum(len(message["content"]) for message in results)
        share = max(600, (limit - rest) // len(results))
        messages = [{**message, "content": message["content"][:share]} if message["role"] == "tool" else message
                    for message in messages]
    last_user = max(index for index, message in enumerate(messages) if message["role"] == "user")
    while last_user > 1 and sum(len(message.get("content") or "") for message in messages) > limit:
        messages = [messages[0], *messages[2:]]
        last_user -= 1
    return messages


def compact(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Схеми без пояснень до очевидних аргументів: для Groq важить кожна тисяча символів."""
    result = []
    for tool in tools:
        function = tool["function"]
        parameters = {name: {key: value for key, value in spec.items()
                             if key in ("type", "enum") or key == "description" and name in EXPLAINED}
                      for name, spec in function["parameters"]["properties"].items()}
        result.append({"type": "function", "function": {
            **function, "parameters": {**function["parameters"], "properties": parameters}}})
    return result


class OpenAICompatible:
    def __init__(self, name: str, model: str, key: str, client: httpx.AsyncClient, base_url: str = ""):
        self.name, self.model, self._key, self._client = name, model, key, client
        self.title = TITLES[name]
        self._url = base_url or URLS[name]

    def _messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        prepared = []
        for message in messages:
            if not message.get("tool_calls"):
                prepared.append(message)
                continue
            calls = []
            for index, call in enumerate(message["tool_calls"]):
                call = dict(call)
                if self.name != "gemini":
                    call.pop("extra_content", None)
                elif index == 0 and "extra_content" not in call:
                    call["extra_content"] = FOREIGN_SIGNATURE
                calls.append(call)
            prepared.append({**message, "tool_calls": calls})
        return prepared

    async def stream(self, messages: list[dict[str, Any]],
                     tools: list[dict[str, Any]],
                     allow_tools: bool = True) -> AsyncIterator[Text | ToolCall]:
        messages = fit(messages, MAX_CHARACTERS.get(self.name, 200_000))
        body: dict[str, Any] = {"model": self.model, "messages": self._messages(messages), "stream": True}
        if self.name in REMINDER:
            body["messages"] = [*body["messages"], {"role": "system", "content": REMINDER[self.name]}]
        if tools:
            body["tools"] = compact(tools) if self.name in MAX_CHARACTERS else tools
            if not allow_tools:  # схеми лишаються: історія вже містить виклики
                body["tool_choice"] = "none"
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        calls: dict[Any, dict[str, Any]] = {}
        finished = False
        try:
            async with self._client.stream("POST", f"{self._url}/chat/completions", json=body,
                                           headers=headers) as response:
                if response.status_code != 200:
                    await response.aread()
                    raise error_for(response, self.title)
                async for chunk in self._chunks(response):
                    finished = finished or chunk is None
                    for choice in (chunk or {}).get("choices") or []:
                        delta = choice.get("delta") or {}
                        finished = finished or bool(choice.get("finish_reason"))
                        if delta.get("content"):
                            yield Text(delta["content"])
                        for part in delta.get("tool_calls") or []:
                            self._collect(calls, part)
        except httpx.HTTPError as error:
            raise LLMError("network", f"{self.title}: немає зв'язку.") from error
        except ValueError as error:
            raise LLMError("server", f"{self.title}: незрозуміла відповідь.") from error
        if not finished:
            raise LLMError("cut", f"{self.title}: відповідь обірвалася.")
        for number, call in enumerate(calls.values()):
            yield ToolCall(call["id"] or f"call_{number}", call["name"], call["arguments"], call["extra"])

    async def _chunks(self, response: httpx.Response) -> AsyncIterator[dict[str, Any] | None]:
        """Події потоку; None — явний кінець."""
        async for line in response.aiter_lines():
            data = line[5:].strip() if line.startswith("data:") else ""
            if data == "[DONE]":
                yield None
                return
            if data:
                chunk = json.loads(data)
                if chunk.get("error"):
                    raise LLMError("server", f"{self.title}: помилка під час відповіді.")
                yield chunk

    @staticmethod
    def _collect(calls: dict[Any, dict[str, Any]], part: dict[str, Any]) -> None:
        """OpenAI ріже аргументи на частини з `index`; Gemini шле цілі виклики без нього."""
        key = part.get("index")
        if key is None or (part.get("id") and key in calls and calls[key]["id"] not in ("", part["id"])):
            key = part.get("id") or (next(reversed(calls)) if calls else 0)
        call = calls.setdefault(key, {"id": "", "name": "", "arguments": "", "extra": {}})
        function = part.get("function") or {}
        call["id"] = part.get("id") or call["id"]
        call["name"] = function.get("name") or call["name"]
        call["arguments"] += function.get("arguments") or ""
        call["extra"] = part.get("extra_content") or call["extra"]

    async def models(self) -> list[str]:
        try:
            response = await self._client.get(f"{self._url}/models",
                                              headers={"Authorization": f"Bearer {self._key}"} if self._key else {})
        except httpx.HTTPError as error:
            raise LLMError("network", f"{self.title}: немає зв'язку.") from error
        if response.status_code != 200:
            raise error_for(response, self.title)
        return sorted(str(item["id"]).removeprefix("models/") for item in response.json().get("data") or [])
