# -*- coding: utf-8 -*-
"""Локальний нейронний голос Piper (необов'язковий; системний голос лишається за замовчуванням).

Нічого не завантажує й не встановлює: пакет `piper-tts` і файли голосу готує користувач
(`tools/download_piper_voice.py`). Усе читання моделі лише з каталогу `models/piper`.
"""
from __future__ import annotations

import json
import re
import threading
import wave
from dataclasses import dataclass
from pathlib import Path

HF_BASE = 'https://huggingface.co/rhasspy/piper-voices/resolve/main/uk/uk_UA'


@dataclass(frozen=True)
class PiperVoiceInfo:
    key: str          # значення tts.piper.voice
    label: str        # назва в налаштуваннях
    model: str        # ім'я файлів без розширення
    url_dir: str      # підтека на сервері голосів
    speaker: str | None = None
    size_mb: int = 77


VOICES = {
    'lada': PiperVoiceInfo('lada', 'Лада · жіночий', 'uk_UA-ukrainian_tts-medium', 'ukrainian_tts/medium', 'lada'),
    'tetiana': PiperVoiceInfo('tetiana', 'Тетяна · жіночий', 'uk_UA-ukrainian_tts-medium',
                              'ukrainian_tts/medium', 'tetiana'),
    'mykyta': PiperVoiceInfo('mykyta', 'Микита · чоловічий', 'uk_UA-ukrainian_tts-medium',
                             'ukrainian_tts/medium', 'mykyta'),
}
DEFAULT_VOICE = 'lada'

_APOSTROPHES = str.maketrans({'ʼ': "'", '’': "'", '‘': "'", '`': "'"})
# Piper не має латинських фонем: відомі назви заміняємо вимовою, решту — побуквено.
_WORDS = {
    'raven': 'рейвен', 'chrome': 'хром', 'google': 'гугл', 'telegram': 'телеграм', 'youtube': 'ютуб',
    'windows': 'віндовс', 'mac': 'мак', 'macos': 'мак ос', 'safari': 'сафарі', 'firefox': 'файрфокс',
    'spotify': 'спотіфай', 'word': 'ворд', 'excel': 'ексель', 'wifi': 'вайфай', 'wi-fi': 'вайфай',
    'pdf': 'пі ді еф', 'usb': 'ю ес бі', 'ai': 'ей ай', 'api': 'ей пі ай', 'gemini': 'джеміні',
    'groq': 'грок', 'whatsapp': 'вотсап', 'discord': 'діскорд', 'zoom': 'зум', 'slack': 'слак',
}
_LETTERS = {
    'a': 'а', 'b': 'б', 'c': 'к', 'd': 'д', 'e': 'е', 'f': 'ф', 'g': 'г', 'h': 'х', 'i': 'і', 'j': 'дж',
    'k': 'к', 'l': 'л', 'm': 'м', 'n': 'н', 'o': 'о', 'p': 'п', 'q': 'к', 'r': 'р', 's': 'с', 't': 'т',
    'u': 'у', 'v': 'в', 'w': 'в', 'x': 'кс', 'y': 'і', 'z': 'з',
}


def prepare_text(text: str) -> str:
    """Лише для Piper: апостроф ASCII, латиниця в кирилицю. Показаний користувачеві текст не змінюється."""
    from services.tts.numbers_uk import speak_numbers
    text = speak_numbers(text.translate(_APOSTROPHES))

    def latin(match):
        word = match.group(0)
        known = _WORDS.get(word.casefold())
        if known is not None:
            return known
        return ''.join(_LETTERS.get(char, '') for char in word.casefold())

    # Карта фонем моделі не має великих літер: без нижнього регістру перша літера речення губиться.
    text = re.sub(r"[A-Za-z][A-Za-z-]*", latin, text).lower()
    # Лапки й подібні знаки не мають фонем: прибираємо, щоб не засмічувати журнал і не збивати інтонацію.
    return re.sub(r"[«»“”„\"‹›]", "", text)


def model_paths(models_dir: Path, key: str):
    info = VOICES[key]
    folder = Path(models_dir) / 'piper'
    return folder / f'{info.model}.onnx', folder / f'{info.model}.onnx.json'


def package_available() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec('piper') is not None
    except (ImportError, ValueError):
        return False


def readiness(models_dir: Path, key: str):
    """(готово, пояснення українською) без завантажень і без імпорту моделі."""
    if key not in VOICES:
        return False, 'Невідомий голос Piper.'
    if not package_available():
        return False, 'Не встановлено пакет piper-tts: python -m pip install -r requirements_piper.txt'
    onnx, config = model_paths(models_dir, key)
    if not onnx.is_file() or not config.is_file():
        return False, f'Немає файлів голосу: python tools/download_piper_voice.py {key}'
    return True, 'Готово'


class PiperSynth:
    """Один екземпляр моделі на процес; синтез у WAV під блокуванням (модель не потокобезпечна)."""

    def __init__(self, models_dir: Path):
        self.models_dir = Path(models_dir)
        self._voice = {}
        self._lock = threading.Lock()

    def _load(self, key):
        voice = self._voice.get(key)
        if voice is None:
            from piper import PiperVoice
            onnx, config = model_paths(self.models_dir, key)
            voice = self._voice[key] = PiperVoice.load(str(onnx), config_path=str(config))
        return voice

    def _speaker_id(self, voice, key):
        speaker = VOICES[key].speaker
        if speaker is None:
            return None
        mapping = voice.config.speaker_id_map
        if speaker not in mapping:
            raise RuntimeError('Голос Piper не містить диктора ' + speaker)
        return mapping[speaker]

    def synthesize(self, key: str, text: str, path: Path, speed: float = 1.0) -> None:
        """Записує WAV у `path` (через тимчасовий файл: обрив не лишає пошкодженого кешу)."""
        from piper import SynthesisConfig
        text = prepare_text(text)
        if not re.search(r'\w', text):
            raise RuntimeError('Немає що озвучувати для Piper')
        with self._lock:
            voice = self._load(key)
            config = SynthesisConfig(speaker_id=self._speaker_id(voice, key),
                                     length_scale=1.0 / speed if speed > 0 else 1.0)
            temporary = Path(str(path) + '.part')
            try:
                with wave.open(str(temporary), 'wb') as wav_file:
                    voice.synthesize_wav(text, wav_file, syn_config=config)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)


def load_voice_catalog_json(models_dir: Path, key: str):
    """Для діагностики: метадані конфігурації моделі (лише читання)."""
    _, config = model_paths(models_dir, key)
    return json.loads(config.read_text(encoding='utf-8'))
