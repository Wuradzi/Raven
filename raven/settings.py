"""Налаштування (JSON) і ключі API (сховище паролів операційної системи)."""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from raven import paths

logger = logging.getLogger(__name__)

PROVIDERS = ("gemini", "groq", "openai", "anthropic", "ollama")
KEY_NAMES = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "openai": "OPENAI_API_KEY",
             "anthropic": "ANTHROPIC_API_KEY"}
DEFAULT_MODELS = {"gemini": "gemini-3.5-flash-lite", "groq": "openai/gpt-oss-20b", "openai": "gpt-5-mini",
                  "anthropic": "claude-haiku-5-5", "ollama": ""}
VOICES = {"mykyta": "Микита", "lada": "Лада", "tetiana": "Тетяна"}


@dataclass
class Settings:
    user_name: str = ""
    city: str = ""
    # Мовна модель
    llm_order: list[str] = field(default_factory=lambda: list(PROVIDERS))
    llm_models: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_MODELS))
    ollama_url: str = "http://localhost:11434"
    # Розпізнавання: auto — слово активації локально, саму репліку точніша хмара з локальним резервом
    stt_engine: str = "auto"  # auto | local | cloud
    stt_model: str = "parakeet"  # parakeet | moonshine
    listen_on_start: bool = True
    wake_word_required: bool = True
    followup_seconds: int = 15
    end_silence_ms: int = 800
    input_device: str = ""
    output_device: str = ""
    # Озвучення
    speak: bool = True
    voice: str = "mykyta"
    speech_speed: float = 1.0
    volume: float = 1.0
    # Приватність
    share_memory: bool = True
    keep_history_days: int = 90
    # Інтерфейс
    close_to_tray: bool = True
    check_updates: bool = True
    setup_done: bool = False

    @classmethod
    def from_dict(cls, raw: dict) -> Settings:
        """Пошкоджене або невідоме поле не ламає запуск: береться типове значення."""
        default = cls()
        values = {}
        for item in fields(cls):
            base = getattr(default, item.name)
            value = raw.get(item.name, base)
            if isinstance(base, float) and isinstance(value, int) and not isinstance(value, bool):
                value = float(value)
            values[item.name] = value if type(value) is type(base) else base
        settings = cls(**values)
        settings.llm_models = {**DEFAULT_MODELS, **{k: str(v) for k, v in settings.llm_models.items() if k in PROVIDERS}}
        order = [name for name in dict.fromkeys(settings.llm_order) if name in PROVIDERS]
        settings.llm_order = order + [name for name in PROVIDERS if name not in order]
        for name, allowed in (("stt_engine", ("auto", "local", "cloud")), ("stt_model", ("parakeet", "moonshine")),
                              ("voice", tuple(VOICES))):
            if getattr(settings, name) not in allowed:
                setattr(settings, name, getattr(default, name))
        settings.speech_speed = min(2.0, max(0.5, settings.speech_speed))
        settings.volume = min(1.0, max(0.0, settings.volume))
        settings.followup_seconds = min(120, max(0, settings.followup_seconds))
        settings.end_silence_ms = min(3000, max(300, settings.end_silence_ms))
        return settings


class SettingsStore:
    def __init__(self, path: Path | None = None):
        self.path = path or paths.data_dir() / "settings.json"
        self._lock = threading.Lock()
        self.current = self._load()

    def _load(self) -> Settings:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Settings()
        except (OSError, ValueError):
            logger.warning("settings unreadable, keeping a copy and using defaults")
            try:
                self.path.replace(self.path.with_suffix(".broken.json"))
            except OSError:
                pass
            return Settings()
        return Settings.from_dict(raw if isinstance(raw, dict) else {})

    def save(self) -> None:
        with self._lock:
            write_private(self.path, json.dumps(asdict(self.current), ensure_ascii=False, indent=2))


def write_private(path: Path, text: str) -> None:
    """Атомарний запис: обрив живлення не лишає напівпорожнього файла."""
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


class Secrets:
    """Ключі API. Порядок: сховище ОС, приватний файл (якщо сховища немає), змінні середовища."""

    SERVICE = "Raven"

    def __init__(self, backend=None, fallback: Path | None = None):
        self._fallback = fallback or paths.data_dir() / "secrets.json"
        self._cache: dict[str, str] = {}
        self._backend = backend if backend is not None else self._system_backend()

    @staticmethod
    def _system_backend():
        if os.environ.get("RAVEN_NO_KEYCHAIN"):
            return None
        try:
            import keyring
            from keyring.backends import chainer, fail

            backend = keyring.get_keyring()
            if isinstance(backend, fail.Keyring) or (isinstance(backend, chainer.ChainerBackend)
                                                     and not backend.backends):
                return None
            return backend
        except Exception:  # сторонні бекенди Linux падають по-різному, коли немає D-Bus
            logger.info("system keychain unavailable")
            return None

    @property
    def location(self) -> str:
        return "сховище паролів системи" if self._backend else f"приватний файл {self._fallback}"

    def _file(self) -> dict:
        try:
            raw = json.loads(self._fallback.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, provider: str) -> str:
        if provider not in KEY_NAMES:
            return ""
        if provider in self._cache:
            return self._cache[provider]
        value = ""
        if self._backend:
            try:
                value = self._backend.get_password(self.SERVICE, provider) or ""
            except Exception as error:
                logger.warning("keychain read failed: %s", type(error).__name__)
        value = value or self._file().get(provider, "") or os.environ.get(KEY_NAMES[provider], "")
        self._cache[provider] = value.strip()
        return self._cache[provider]

    def set(self, provider: str, value: str) -> None:
        value = value.strip()
        if self._backend:
            try:
                if value:
                    self._backend.set_password(self.SERVICE, provider, value)
                elif self._backend.get_password(self.SERVICE, provider):
                    self._backend.delete_password(self.SERVICE, provider)
                self._cache[provider] = value
                return
            except Exception as error:
                logger.warning("keychain write failed, using private file: %s", type(error).__name__)
        stored = self._file()
        stored.pop(provider, None)
        if value:
            stored[provider] = value
        write_private(self._fallback, json.dumps(stored))
        self._cache[provider] = value
