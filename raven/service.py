"""Raven без інтерфейсу: збирає всі частини й тримає їх у власному потоці asyncio.

Методи можна викликати з будь-якого потоку; події приходять у `listener(Event)` з потоків Raven.
"""

from __future__ import annotations

import asyncio
import logging
import sys
import threading
from collections.abc import Callable
from datetime import datetime

import httpx

from raven import REPOSITORY, __version__, phrases, system
from raven.assistant import Assistant, Event
from raven.llm import LLMError, Router
from raven.llm.base import http_client
from raven.memory import Memory
from raven.programs import Programs
from raven.settings import Secrets, SettingsStore
from raven.speech.audio import Player
from raven.speech.listener import Listener
from raven.speech.stt import Recognizer
from raven.speech.tts import Speaker
from raven.store import Store
from raven.tools import Context, build_registry

logger = logging.getLogger(__name__)


class Service:
    def __init__(self, listener: Callable[[Event], None], audio: bool = True):
        self._emit_out = listener
        self.settings_store = SettingsStore()
        self.secrets = Secrets()
        self.store = Store()
        self.memory = Memory()
        self.programs = Programs()
        self.system = system.current()
        self.audio = audio
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name="raven_core")
        self._thread.start()
        self.player = Player(lambda: self.settings.output_device)
        self.speaker = Speaker(lambda: self.settings, self.system, self.player, self._speaking)
        self.recognizer = Recognizer(lambda: self.settings, self.secrets)
        self.listener = Listener(lambda: self.settings, self.recognizer, self.speaker, self._heard, self._mic_state,
                                 self.interrupt, lambda text: self.emit(Event("error", text)))
        self._voice_turn = False
        self.submit(self._setup()).result(30)

    @property
    def settings(self):
        return self.settings_store.current

    async def _setup(self) -> None:
        client = http_client()
        self.router = Router(lambda: self.settings, self.secrets, client)
        self.client = client
        self.context = Context(self.system, self.store, self.memory, lambda: self.settings, client, self.secrets,
                               self.programs)
        self.assistant = Assistant(self.router, build_registry(self.context), self.context, self.emit)
        self.store.purge(self.settings.keep_history_days)
        self._ticker = asyncio.create_task(self._tick())

    def submit(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop)

    # --- події ---
    def emit(self, event: Event) -> None:
        if event.kind == "sentence" and self.audio:
            self.speaker.say(event.text)
        elif event.kind == "state":
            self.listener.busy = event.text == "thinking"
            if event.text == "idle" and not self.speaker.speaking:
                self._reply_finished()
        elif event.kind == "confirm":
            self.listener.waiting_answer = True
        elif event.kind == "confirm_closed":
            self.listener.waiting_answer = False
        self._emit_out(event)

    def _speaking(self, speaking: bool) -> None:
        self._emit_out(Event("speaking", data=speaking))
        if not speaking and not self.listener.busy:
            self._reply_finished()

    def _reply_finished(self) -> None:
        """Після голосової репліки можна відповісти без слова активації."""
        if self._voice_turn:
            self._voice_turn = False  # пізніше нагадування не має саме відкривати мікрофон
            self.listener.open_window()

    def _mic_state(self, state: str) -> None:
        if state == "called":
            self.speaker.say("Слухаю.")
        elif state == "unclear":
            self.speaker.say("Не розчув, повтори, будь ласка.")
        self._emit_out(Event("mic", state))

    def _heard(self, text: str, truncated: bool) -> None:
        if phrases.is_stop(text) and not self.listener.waiting_answer:
            self.listener.close_window()
            self.interrupt()
            return
        self.ask(text, spoken=True, unreliable=truncated)

    # --- дії користувача ---
    def ask(self, text: str, spoken: bool = False, unreliable: bool = False) -> None:
        self._voice_turn = spoken
        self.speaker.stop()
        self.submit(self.assistant.handle(text, spoken, unreliable))

    def interrupt(self) -> None:
        self.speaker.stop()
        self.submit(self.assistant.cancel(keep_pending=True))

    def new_conversation(self) -> None:
        self.interrupt()
        self._loop.call_soon_threadsafe(self.assistant.new_conversation)

    def set_listening(self, enabled: bool) -> None:
        if enabled:
            self.listener.start()
        else:
            self.listener.stop()

    def talk_now(self) -> None:
        """Кнопка мікрофона: слухати одразу, без слова активації."""
        self.interrupt()
        self.listener.start()
        self.listener.open_window(20)
        self._emit_out(Event("mic", "attentive"))

    def apply_settings(self) -> None:
        self.settings_store.save()
        self.router.reset()
        self.recognizer.cloud.reset()
        if self.listener.running:  # новий мікрофон чи модель
            self.listener.stop()
            self.listener.start()

    def warm_up(self) -> None:
        """Завантажує моделі заздалегідь, щоб перша відповідь не чекала."""
        def load() -> None:
            try:
                if self.speaker.voice.ready:
                    self.speaker.voice.load()
                if self.recognizer.local.ready:
                    self.recognizer.local.load()
                self.system.apps()
            except Exception:
                logger.exception("warm up failed")

        threading.Thread(target=load, daemon=True, name="raven_warmup").start()

    # --- нагадування ---
    async def _tick(self) -> None:
        while True:
            try:
                self.assistant.expire()
                for item in self.store.take_due():
                    late = datetime.now().timestamp() - item.due > 120
                    lead = "Таймер" if item.kind == "timer" else "Пропущене нагадування" if late else "Нагадування"
                    text = f"{lead}: {item.text}."
                    self.store.add_message("assistant", text)
                    self.emit(Event("reminder", text))
                    self.emit(Event("sentence", text))
            except Exception:
                logger.exception("reminder tick failed")
            await asyncio.sleep(1)

    # --- перевірки для налаштувань ---
    async def check_key(self, provider: str, key: str) -> str:
        """Порожній рядок — ключ працює, інакше причина. Токенів не витрачає."""
        try:
            await self.router.provider(provider, key).models()
            return ""
        except LLMError as error:
            return str(error)

    async def newer_version(self) -> str:
        """Назва новішого релізу або порожній рядок."""
        try:
            response = await self.client.get(f"https://api.github.com/repos/{REPOSITORY}/releases/latest", timeout=8)
            tag = response.json().get("tag_name", "") if response.status_code == 200 else ""
            as_tuple = lambda value: tuple(int(part) for part in value.lstrip("v").split("."))  # noqa: E731
            return tag if tag and as_tuple(tag) > as_tuple(__version__) else ""
        except (httpx.HTTPError, ValueError):
            return ""

    def close(self) -> None:
        self.listener.stop(wait=0.7)  # модель може саме завантажуватися; виходу це не має затримувати
        self.speaker.stop()
        self.programs.stop()

        async def finish() -> None:
            self._ticker.cancel()
            await self.assistant.cancel()
            await self.router.close()

        try:
            self.submit(finish()).result(5)
        except Exception:
            logger.warning("shutdown incomplete")
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(3)
        self.store.close()


def platform_name() -> str:
    return {"darwin": "macOS", "win32": "Windows"}.get(sys.platform, "Linux")
