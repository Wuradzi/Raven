"""Озвучення черги речень нейронним голосом; синтез випереджає відтворення на одне речення."""

from __future__ import annotations

import logging
import queue
import subprocess
import threading
import unicodedata

import numpy as np

from raven.speech.models import MODELS
from raven.speech.normalize import for_speech

logger = logging.getLogger(__name__)
SPEAKERS = {"lada": 0, "mykyta": 1, "tetiana": 2}


class Voice:
    def __init__(self) -> None:
        self._engine = None
        self._symbols: set[str] = set()
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return MODELS["voice"].ready()

    def load(self) -> None:
        with self._lock:
            if self._engine is not None:
                return
            import sherpa_onnx

            model = MODELS["voice"]
            tokens = (model.folder / "tokens.txt").read_text(encoding="utf-8").splitlines()
            self._symbols = {line.rsplit(" ", 1)[0] for line in tokens} - {"_", "^", "$"} | {" "}
            self._engine = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(num_threads=2, vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                    model=model.file("uk_UA-ukrainian_tts-medium.onnx"), tokens=model.file("tokens.txt"),
                    data_dir=str(model.folder / "espeak-ng-data")))))

    def synthesize(self, text: str, voice: str = "mykyta", speed: float = 1.0) -> tuple[np.ndarray, int]:
        """Модель приймає літери, а не фонеми, тому шлемо їхні коди напряму."""
        self.load()
        import sherpa_onnx

        letters = [ord(char) for char in unicodedata.normalize("NFD", for_speech(text).lower().replace("—", ","))
                   if char in self._symbols]
        if not any(chr(code).isalpha() for code in letters):
            return np.zeros(0, np.float32), 22050
        config = sherpa_onnx.GenerationConfig()
        config.sid, config.speed, config.phoneme_codepoints = SPEAKERS[voice], speed, [letters]
        with self._lock:
            audio = self._engine.generate("", config)
        return np.asarray(audio.samples, np.float32), audio.sample_rate


class Speaker:
    """Черга відтворення. `stop()` замовкає одразу й відкидає все, що ще не прозвучало."""

    def __init__(self, settings, system, player, on_state=lambda speaking: None, voice: Voice | None = None):
        self._settings, self._system, self._player, self._on_state = settings, system, player, on_state
        self.voice = voice or Voice()
        self._texts: queue.Queue = queue.Queue()
        self._audio: queue.Queue = queue.Queue(maxsize=2)
        self._generation = 0
        self._pending = 0
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self.current = ""
        self.recent: list[str] = []
        for target in (self._synthesize, self._play):
            threading.Thread(target=target, daemon=True, name=f"raven{target.__name__}").start()

    @property
    def player(self):
        return self._player

    @property
    def speaking(self) -> bool:
        return self._pending > 0

    def say(self, text: str) -> None:
        if not self._settings().speak or not for_speech(text):
            return
        with self._lock:
            self._pending += 1
            first = self._pending == 1
            generation = self._generation
        if first:
            self._on_state(True)
        self._texts.put((generation, text))

    def stop(self) -> None:
        with self._lock:
            self._generation += 1
            process = self._process
        self._player.stop()
        if process and process.poll() is None:
            process.terminate()

    def _done(self) -> None:
        with self._lock:
            self._pending -= 1
            last = self._pending == 0
        if last:
            self.current = ""
            self._on_state(False)

    def _synthesize(self) -> None:
        while True:
            generation, text = self._texts.get()
            audio = None
            if generation == self._generation and self.voice.ready:
                settings = self._settings()
                try:
                    audio = self.voice.synthesize(text, settings.voice, settings.speech_speed)
                except Exception:
                    logger.exception("speech synthesis failed")
            self._audio.put((generation, text, audio))

    def _play(self) -> None:
        while True:
            generation, text, audio = self._audio.get()
            try:
                if generation == self._generation:
                    self.current = text
                    self.recent = [*self.recent[-4:], text]
                    if audio is not None:
                        samples, rate = audio
                        self._player.play(samples * self._settings().volume, rate,
                                          lambda expected=generation: expected == self._generation)
                    else:
                        self._system_voice(text)
            except Exception:
                logger.exception("playback failed")
            finally:
                self._done()

    def _system_voice(self, text: str) -> None:
        command = self._system.say_command(for_speech(text))
        if command:
            self._process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self._process.wait()
