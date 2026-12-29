"""Claude через Messages API: інший формат повідомлень, тому окремий клієнт."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from raven.llm.base import LLMError, Text, ToolCall, error_for

URL = "https://api.anthropic.com/v1"


def convert(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    system, result = [], []

    def add(role: str, blocks: list[dict[str, Any]]) -> None:
        if result and result[-1]["role"] == role:  # API вимагає чергування ролей
            result[-1]["content"].extend(blocks)
        elif blocks:
            result.append({"role": role, "content": blocks})

    for message in messages:
        role, text = message["role"], message.get("content") or ""
        if role == "system":
            system.append(text)
        elif role == "tool":
            add("user", [{"type": "tool_result", "tool_use_id": message["tool_call_id"], "content": text}])
        else:
            blocks = [{"type": "text", "text": text}] if text.strip() else []
            for call in message.get("tool_calls") or []:
                blocks.append({"type": "tool_use", "id": call["id"], "name": call["function"]["name"],
                               "input": json.loads(call["function"]["arguments"] or "{}")})
            add(role, blocks)
    while result and result[0]["role"] != "user":
        result.pop(0)
    return "\n\n".join(system), result


class Anthropic:
    name, title = "anthropic", "Claude"

    def __init__(self, model: str, key: str, client: httpx.AsyncClient):
        self.model, self._client = model, client
        self._headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}

    async def stream(self, messages: list[dict[str, Any]],
                     tools: list[dict[str, Any]],
                     allow_tools: bool = True) -> AsyncIterator[Text | ToolCall]:
        system, converted = convert(messages)
        body: dict[str, Any] = {"model": self.model, "max_tokens": 2048, "system": system, "messages": converted,
                                "stream": True}
        if tools:
            body["tools"] = [{"name": tool["function"]["name"], "description": tool["function"]["description"],
                              "input_schema": tool["function"]["parameters"]} for tool in tools]
            body["tool_choice"] = {"type": "auto" if allow_tools else "none"}
        calls: dict[int, dict[str, str]] = {}
        finished = False
        try:
            async with self._client.stream("POST", f"{URL}/messages", json=body, headers=self._headers) as response:
                if response.status_code != 200:
                    await response.aread()
                    raise error_for(response, self.title)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    event = json.loads(line[5:])
                    kind = event.get("type")
                    finished = finished or kind == "message_stop"
                    if kind == "error":
                        raise LLMError("server", "Claude: помилка під час відповіді.")
                    if kind == "content_block_start" and event["content_block"]["type"] == "tool_use":
                        block = event["content_block"]
                        calls[event["index"]] = {"id": block["id"], "name": block["name"], "arguments": ""}
                    elif kind == "content_block_delta":
                        delta = event["delta"]
                        if delta["type"] == "text_delta":
                            yield Text(delta["text"])
                        elif delta["type"] == "input_json_delta":
                            calls[event["index"]]["arguments"] += delta["partial_json"]
        except httpx.HTTPError as error:
            raise LLMError("network", "Claude: немає зв'язку.") from error
        except (ValueError, KeyError) as error:
            raise LLMError("server", "Claude: незрозуміла відповідь.") from error
        if not finished:
            raise LLMError("cut", "Claude: відповідь обірвалася.")
        for call in calls.values():
            yield ToolCall(call["id"], call["name"], call["arguments"])

    async def models(self) -> list[str]:
        try:
            response = await self._client.get(f"{URL}/models?limit=100", headers=self._headers)
        except httpx.HTTPError as error:
            raise LLMError("network", "Claude: немає зв'язку.") from error
        if response.status_code != 200:
            raise error_for(response, self.title)
        return sorted(item["id"] for item in response.json().get("data") or [])
