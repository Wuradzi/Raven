"""Голосовий цикл: виявлення фрази, слово активації, вікно продовження, переривання."""

from __future__ import annotations

import difflib
import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable

import numpy as np

from raven import phrases
from raven.speech.audio import BLOCK, RATE, Microphone
from raven.speech.models import MODELS

logger = logging.getLogger(__name__)
PREROLL_BLOCKS = 14  # ~450 мс перед виявленим голосом: інакше губиться перший склад
MAX_SECONDS = 30
MIN_SPEECH_BLOCKS = 5


class Segmenter:
    """Збирає фразу з 32-мс блоків. Повертає (аудіо, чи обірвано за довжиною) або None."""

    def __init__(self, end_silence_ms: int, detect: Callable[[np.ndarray], bool] | None = None):
        self._detect = detect or self._silero()
        self.end_blocks = max(1, round(end_silence_ms * RATE / 1000 / BLOCK))
        self._before: deque[np.ndarray] = deque(maxlen=PREROLL_BLOCKS)
        self._phrase: list[np.ndarray] = []
        self._voiced = self._silent = 0

    @staticmethod
    def _silero() -> Callable[[np.ndarray], bool]:
        import sherpa_onnx

        config = sherpa_onnx.VadModelConfig()
        config.silero_vad.model = MODELS["vad"].file("silero_vad.onnx")
        config.silero_vad.threshold = 0.5
        config.silero_vad.min_silence_duration = 0.1
        config.silero_vad.min_speech_duration = 0.1
        config.silero_vad.window_size = BLOCK
        config.sample_rate = RATE
        detector = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=MAX_SECONDS + 5)

        def detect(block: np.ndarray) -> bool:
            detector.accept_waveform(block)
            while not detector.empty():
                detector.pop()
            return detector.is_speech_detected()

        return detect

    @property
    def active(self) -> bool:
        return bool(self._phrase)

    def reset(self) -> None:
        self._before.clear()
        self._phrase, self._voiced, self._silent = [], 0, 0

    def feed(self, block: np.ndarray) -> tuple[np.ndarray, bool] | None:
        voiced = self._detect(block)
        if not self._phrase:
            self._before.append(block)
            if voiced:
                self._phrase, self._voiced, self._silent = list(self._before), 1, 0
            return None
        self._phrase.append(block)
        self._voiced += voiced
        self._silent = 0 if voiced else self._silent + 1
        too_long = len(self._phrase) * BLOCK >= MAX_SECONDS * RATE
        if self._silent < self.end_blocks and not too_long:
            return None
        phrase, enough = np.concatenate(self._phrase), self._voiced >= MIN_SPEECH_BLOCKS
        self.reset()
        return (phrase, too_long) if enough else None


class Listener:
    """`on_text(текст, обірвано)` для репліки, `on_state(стан)` для індикатора, `on_stop()` для переривання."""

    def __init__(self, settings, recognizer, speaker, on_text, on_state, on_stop, on_error,
                 microphone=Microphone, segmenter=Segmenter):
        self._settings, self._recognizer, self._speaker = settings, recognizer, speaker
        self._on_text, self._on_state, self._on_stop, self._on_error = on_text, on_state, on_stop, on_error
        self._microphone, self._segmenter = microphone, segmenter
        self._thread: threading.Thread | None = None
        self._halt = threading.Event()
        self._open_until = 0.0
        self.waiting_answer = False  # Raven чекає «так» чи «ні»
        self.busy = False  # модель ще відповідає
        self._last_spoke = 0.0
        self._began_attentive = False

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if not self.running:
            self._halt.clear()
            self._thread = threading.Thread(target=self._run, daemon=True, name="raven_listener")
            self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(3)
        self._thread = None

    def open_window(self, seconds: float | None = None) -> None:
        """Деякий час слухати без слова активації."""
        self._open_until = time.monotonic() + (self._settings().followup_seconds if seconds is None else seconds)

    def close_window(self) -> None:
        self._open_until = 0

    @property
    def attentive(self) -> bool:
        return self.waiting_answer or not self._settings().wake_word_required or time.monotonic() < self._open_until

    def _run(self) -> None:
        microphone = None
        failures = quiet = 0
        try:
            if self._recognizer.local.ready:
                self._recognizer.local.load()
            segmenter = self._segmenter(self._settings().end_silence_ms)
            while not self._halt.is_set():
                if microphone is None:
                    try:
                        microphone = self._microphone(self._settings().input_device)
                        microphone.start()
                        failures = 0
                    except Exception as error:
                        logger.warning("microphone failed: %s", type(error).__name__)
                        microphone, failures = None, failures + 1
                        if failures == 1:
                            self._on_error("Мікрофон недоступний. Перевір, чи його під'єднано й чи дозволено Raven "
                                           "доступ до нього.")
                        self._halt.wait(min(10, 2 * failures))
                        continue
                try:
                    block = microphone.blocks.get(timeout=1)
                except queue.Empty:
                    if not microphone.alive:  # навушники від'єднали: відкриваємо системний пристрій
                        microphone.stop()
                        microphone = None
                        segmenter.reset()
                    continue
                quiet = 0 if block.any() else quiet + 1
                if quiet == 150:  # ~5 с абсолютних нулів: система мовчки глушить мікрофон без дозволу
                    self._on_error("Мікрофон не передає звуку. Перевір дозвіл на мікрофон для Raven у параметрах системи.")
                self._step(segmenter, block)
        except Exception:
            logger.exception("listener crashed")
            self._on_error("Прослуховування зупинилося через збій. Увімкни мікрофон ще раз.")
        finally:
            if microphone:
                microphone.stop()
            self._on_state("off")

    def _step(self, segmenter, block: np.ndarray) -> None:
        if self._speaker.speaking:
            self._last_spoke = time.monotonic()
        was_active = segmenter.active
        found = segmenter.feed(block)
        if segmenter.active and not was_active:
            self._began_attentive = self.attentive  # вікно могло закритися, поки людина ще говорить
        if segmenter.active != was_active or found:
            self._on_state("hearing" if segmenter.active else "attentive" if self.attentive else "waiting")
        if found:
            # Фраза починалася раніше, ніж закінчилася: важливо, чи Raven говорив упродовж неї.
            duration = len(found[0]) / RATE
            overlapped = self._last_spoke > time.monotonic() - duration + 0.2
            self._phrase(found[0], found[1], overlapped)

    def _phrase(self, samples: np.ndarray, truncated: bool, overlapped: bool) -> None:
        attentive = self.attentive or self._began_attentive
        started = time.monotonic()
        heard = self._recognizer.hear(samples)
        called, rest = phrases.strip_wake(heard)
        if overlapped or self.busy:
            # Під час власної мови мікрофон чує й динаміки: реагуємо лише на явне звертання або «стоп».
            if phrases.is_stop(heard) and not self._echo(heard):
                self._on_stop()
                self.open_window()
                return
            if not called or self._echo(heard):
                return
            self._on_stop()
        elif not called and not attentive:
            return
        if called and not phrases.plain(rest):
            self.open_window(max(8, self._settings().followup_seconds))
            self._on_state("called")
            return
        transcript = self._recognizer.refine(samples, heard)
        final_called, final = phrases.strip_wake(transcript.text)
        text = final if final_called and phrases.plain(final) else transcript.text
        logger.info("phrase %.1fs engine=%s in %.2fs", len(samples) / RATE, transcript.engine,
                    time.monotonic() - started)
        if text:
            self._on_text(text, truncated)
        elif called or self.waiting_answer:
            self._on_state("unclear")

    def _echo(self, heard: str) -> bool:
        """Чи це власний голос Raven, підхоплений мікрофоном."""
        mine = phrases.plain(" ".join([*self._speaker.recent, self._speaker.current]))
        value = phrases.plain(heard)
        if not value or not mine:
            return False
        block = difflib.SequenceMatcher(None, value, mine, autojunk=False).find_longest_match()
        return block.size >= max(4, 0.7 * len(value))
