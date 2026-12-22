"""Голосове «Рейвен, стоп» під час озвучення (за замовчуванням вимкнено, `barge_in.enabled`).

Окремий вузький детектор: локальний Vosk (вільне розпізнавання), лише поки Raven говорить. Його
результат НІКОЛИ не потрапляє в конвеєр ходу: не підтверджує дій, не заповнює відкритих запитів, не
запускає диспетчеризації. Єдиний ефект — зупинити озвучення й відповідь-розмову (`on_stop`).
Раніше «Рейвен, стоп» під час озвучення губилося, бо звичайний запис у цей час призупинено.
"""
from __future__ import annotations

import json
import logging
import queue
import re
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

# Мала модель Vosk не розпізнає закритої граматики (перевірено 11.12.2026: «» для будь-якого слова) і
# видає «стопи» замість «стоп», тому слухаємо вільно й шукаємо СУМІЖНУ пару «Рейвен + стоп-слово».
# Голе «стоп» не спрацьовує: Raven сам може вимовити це слово у відповіді. Мовлення Raven змішується
# з голосом користувача в одному сегменті, тож шукаємо пару в часткових результатах, а не в цілому тексті.
_STOP_PAIR = re.compile(r"\bрейвен\w*\s+(?:ст[оа][пбк]\w*|зупин\w*|замовкн\w*|досить)\b")


def is_stop_phrase(text: str) -> bool:
    """У тексті є суміжна пара «Рейвен» + стоп-слово (будь-яке оточення дозволене)."""
    cleaned = re.sub(r"[^\w\s]", " ", str(text).lower())
    return bool(_STOP_PAIR.search(" ".join(cleaned.split())))


class BargeInMonitor:
    """Слухає мікрофон у фоновому потоці й викликає `on_stop()` на стоп-фразі (не частіше разу на запуск)."""

    def __init__(self, model_path: Path, *, device=None, sample_rate: int = 16000, on_stop=None):
        self.model_path, self.device, self.rate = Path(model_path), device, sample_rate
        self.on_stop = on_stop
        self._model = None
        self._thread: threading.Thread | None = None
        self._halt = threading.Event()

    @property
    def available(self) -> bool:
        return self.model_path.is_dir()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running or not self.available:
            return
        self._halt.clear()
        self._thread = threading.Thread(target=self._run, name="barge-in", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def _recognizer(self):
        from vosk import KaldiRecognizer, Model
        if self._model is None:
            self._model = Model(str(self.model_path))
        return KaldiRecognizer(self._model, self.rate)

    @staticmethod
    def _heard(recognizer, data: bytes) -> str:
        if recognizer.AcceptWaveform(data):
            return json.loads(recognizer.Result()).get("text", "")
        return json.loads(recognizer.PartialResult()).get("partial", "")

    def _run(self) -> None:
        try:
            import sounddevice as sd
            recognizer = self._recognizer()
            logger.info("barge_in.listening")
            last = ""
            blocks: queue.Queue[bytes] = queue.Queue(maxsize=100)

            def callback(data, frames, time_info, status):
                try:
                    blocks.put_nowait(bytes(data))
                except queue.Full:
                    pass

            with sd.RawInputStream(samplerate=self.rate, blocksize=self.rate // 10, device=self.device,
                                   dtype="int16", channels=1, callback=callback):
                while not self._halt.is_set():
                    try:
                        data = blocks.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    text = self._heard(recognizer, data)
                    if text and text != last:
                        last = text
                        logger.info("barge_in.heard words=%d", len(text.split()))
                    if text and is_stop_phrase(text):
                        logger.info("barge_in.stop phrase_matched=true")
                        if self.on_stop is not None:
                            self.on_stop()
                        return
        except Exception:
            logger.exception("barge_in monitor failed")
