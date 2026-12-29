import asyncio
import json

import pytest

from raven.assistant import Assistant
from raven.llm import Text, ToolCall
from raven.memory import Memory
from raven.programs import Programs
from raven.settings import Settings
from raven.store import Store
from raven.system.base import ActionError, App, System
from raven.tools import Context, build_registry


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("RAVEN_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("RAVEN_NO_KEYCHAIN", "1")
    for name in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


class FakeSystem(System):
    title = "Тест"
    features = frozenset({"apps", "volume", "media", "desktop", "lock", "screenshot"})

    def __init__(self):
        super().__init__()
        self.log = []
        self.level = 50

    def scan_apps(self):
        return [App("Calculator", "calc"), App("Safari", "safari"), App("Google Chrome", "chrome"), App("Telegram", "tg")]

    def launch(self, app):
        self.log.append(("launch", app.name))
        return True

    def quit(self, app):
        self.log.append(("quit", app.name))
        return True

    def volume(self):
        return self.level

    def set_volume(self, percent):
        self.level = percent
        self.log.append(("volume", percent))
        return percent

    def set_muted(self, muted):
        self.muted = muted

    def media(self, action):
        raise ActionError("Плеєр не запущено.")

    def open_url(self, url):
        self.log.append(("url", url))

    def edit_text(self, path):
        self.log.append(("edit", path.name))

    def open_path(self, path):
        self.log.append(("path", path.name))


class ScriptedRouter:
    """Замість мовної моделі: кожен крок — текст, список викликів або виняток."""

    def __init__(self, *steps):
        self.steps, self.requests, self.last_used = list(steps), [], "gemini"

    def available(self):
        return ["gemini"]

    async def stream(self, messages, tools, allow_tools=True):
        self.requests.append((json.loads(json.dumps(messages)), allow_tools))
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        for part in step if isinstance(step, list) else [step]:
            await asyncio.sleep(0)
            if isinstance(part, Exception):
                raise part
            yield Text(part) if isinstance(part, str) else part


def call(tool, /, **arguments):
    return ToolCall(f"id_{tool}_{len(arguments)}", tool, json.dumps(arguments, ensure_ascii=False))


class Bench:
    def __init__(self, *steps, client=None):
        self.system, self.store, self.memory = FakeSystem(), Store(":memory:"), Memory()
        self.settings, self.events = Settings(), []
        self.programs = Programs(self.memory.folder.parent / "programs")
        self.context = Context(self.system, self.store, self.memory, lambda: self.settings, client,
                               programs=self.programs)
        self.router = ScriptedRouter(*steps)
        self.registry = build_registry(self.context)
        self.assistant = Assistant(self.router, self.registry, self.context, self.events.append)

    async def ask(self, text, **options):
        start = len(self.events)
        await self.assistant.handle(text, **options)
        return " ".join(event.text for event in self.events[start:] if event.kind == "sentence")

    def kinds(self):
        return [event.kind for event in self.events]


@pytest.fixture
def run():
    return asyncio.run
