"""Опис інструментів і перевірка аргументів. Ризик визначає код, а не мовна модель."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any


class Risk(IntEnum):
    READ = 0  # лише читає
    ACT = 1  # змінює щось, але легко повернути назад
    CONFIRM = 2  # лише після «так»


class ToolError(Exception):
    """Причина відмови: її побачить модель і почує користувач."""


@dataclass
class Result:
    text: str
    untrusted: bool = False  # містить чужий текст: вебсторінку чи документ
    sources: list[tuple[str, str]] = field(default_factory=list)  # (назва, адреса)
    display: str = ""  # показати на екрані, але не озвучувати: код, вивід програми


@dataclass
class Tool:
    name: str
    description: str
    run: Callable[..., Result | str | Awaitable[Result | str]]
    parameters: dict[str, dict[str, Any]] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    risk: Risk = Risk.READ
    # Запитання для підтвердження; може уточнити аргументи, щоб виконати рівно те, про що спитали.
    question: Callable[[dict[str, Any]], str] | None = None
    status: str = ""
    # Змінює лише теку програм Raven зі збереженням версій, тому чужий текст у ході підтвердження не вимагає.
    workspace: bool = False

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": {"type": "object", "properties": {
                name: {key: value for key, value in spec.items() if key != "raw"}
                for name, spec in self.parameters.items()}, "required": list(self.required)}}}

    def parse(self, raw: str) -> dict[str, Any]:
        try:
            values = json.loads(raw or "{}")
        except ValueError:
            raise ToolError("Аргументи мають бути правильним JSON.") from None
        if not isinstance(values, dict):
            raise ToolError("Аргументи мають бути об'єктом.")
        clean: dict[str, Any] = {}
        for name, spec in self.parameters.items():
            value = values.get(name)
            if spec.get("raw") and isinstance(value, str) and (value or name not in self.required):
                clean[name] = value  # код: відступи й порожній рядок мають значення
                continue
            if value is None or value == "" and name not in self.required:
                if name in self.required:
                    raise ToolError(f"Бракує аргументу {name}.")
                continue
            clean[name] = self._value(name, value, spec)
        return clean

    @staticmethod
    def _value(name: str, value: Any, spec: dict[str, Any]) -> Any:
        kind = spec["type"]
        if kind == "string":
            if not isinstance(value, str) or not value.strip():
                raise ToolError(f"{name} має бути непорожнім текстом.")
            value = value.strip()
        elif kind == "integer":
            if isinstance(value, bool):
                raise ToolError(f"{name} має бути числом.")
            try:
                value = round(float(value))
            except (TypeError, ValueError, OverflowError):
                raise ToolError(f"{name} має бути числом.") from None
            if not spec.get("minimum", value) <= value <= spec.get("maximum", value):
                raise ToolError(f"{name} має бути від {spec.get('minimum')} до {spec.get('maximum')}.")
        elif kind == "boolean" and not isinstance(value, bool):
            raise ToolError(f"{name} має бути true або false.")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError(f"{name} має бути одним із: {', '.join(spec['enum'])}.")
        return value

    async def __call__(self, arguments: dict[str, Any]) -> Result:
        if inspect.iscoroutinefunction(self.run):
            value = await self.run(**arguments)
        else:
            value = await asyncio.to_thread(self.run, **arguments)
        return value if isinstance(value, Result) else Result(value)


class Registry:
    def __init__(self, tools: list[Tool]):
        self.tools = {tool.name: tool for tool in tools}

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self.tools.values()]

    def get(self, name: str) -> Tool:
        if name not in self.tools:
            raise ToolError(f"Інструмента {name} немає.")
        return self.tools[name]


@dataclass
class Context:
    """Залежності інструментів; у тестах підставні."""

    system: Any
    store: Any
    memory: Any
    settings: Callable[[], Any]
    client: Any
    secrets: Any = None
    programs: Any = None
