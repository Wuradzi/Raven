"""Мікрофон і динаміки через PortAudio."""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable

import numpy as np

logger = logging.getLogger(__name__)
RATE = 16000
BLOCK = 512  # 32 мс — розмір вікна Silero


def devices(kind: str) -> list[str]:
    import sounddevice

    channels = "max_input_channels" if kind == "input" else "max_output_channels"
    return list(dict.fromkeys(item["name"] for item in sounddevice.query_devices() if item[channels] > 0))


def _device(name: str, kind: str) -> int | None:
    """Номер пристрою за назвою; відключений пристрій замінює системний."""
    if not name:
        return None
    import sounddevice

    channels = "max_input_channels" if kind == "input" else "max_output_channels"
    return next((index for index, item in enumerate(sounddevice.query_devices())
                 if item["name"] == name and item[channels] > 0), None)


def resample(samples: np.ndarray, source: int, target: int) -> np.ndarray:
    if source == target or not len(samples):
        return samples.astype(np.float32)
    if source > target:  # простий фільтр проти накладання частот
        width = max(1, round(source / target))
        samples = np.convolve(samples, np.ones(width) / width, mode="same")
    length = max(1, round(len(samples) * target / source))
    return np.interp(np.linspace(0, len(samples) - 1, length), np.arange(len(samples)), samples).astype(np.float32)


class Microphone:
    def __init__(self, name: str = ""):
        self._name = name
        self.blocks: queue.Queue[np.ndarray] = queue.Queue(maxsize=400)
        self._stream = None
        self._rest = np.zeros(0, np.float32)

    def start(self) -> None:
        import sounddevice

        device = _device(self._name, "input")
        try:
            self._open(device, RATE)
        except sounddevice.PortAudioError:  # пристрій не вміє 16 кГц: беремо його частоту
            info = sounddevice.query_devices(device, "input")
            self._open(device, int(info["default_samplerate"]))

    def _open(self, device, rate: int) -> None:
        import sounddevice

        def callback(data, frames, time_info, status):
            samples = resample(data[:, 0].copy(), rate, RATE)
            self._rest = np.concatenate([self._rest, samples])
            while len(self._rest) >= BLOCK:
                block, self._rest = self._rest[:BLOCK], self._rest[BLOCK:]
                try:
                    self.blocks.put_nowait(block)
                except queue.Full:
                    pass

        self._stream = sounddevice.InputStream(samplerate=rate, channels=1, dtype="float32", device=device,
                                               blocksize=round(BLOCK * rate / RATE), callback=callback)
        self._stream.start()

    @property
    def alive(self) -> bool:
        return self._stream is not None and self._stream.active

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream:
            stream.close()


class Player:
    def __init__(self, device: Callable[[], str] = lambda: ""):
        self._device = device
        self._halt = threading.Event()
        self._paused_until = 0.0
        self._levels: deque[tuple[float, float]] = deque(maxlen=40)

    def level(self) -> float:
        """Найбільша гучність відтвореного за останні 0,7 с: охоплює й затримку буфера."""
        since = time.monotonic() - 0.7
        return max((value for moment, value in list(self._levels) if moment >= since), default=0.0)

    def pause(self, seconds: float) -> None:
        """Тиша з продовженням із того самого місця; має строк, тож відповідь не зависне."""
        self._paused_until = time.monotonic() + seconds

    def resume(self) -> None:
        self._paused_until = 0.0

    @property
    def paused(self) -> bool:
        return time.monotonic() < self._paused_until

    def play(self, samples: np.ndarray, rate: int, wanted: Callable[[], bool] = lambda: True) -> None:
        if not len(samples):
            return
        import sounddevice

        self._halt.clear()
        device = _device(self._device(), "output")
        # Коротка тиша наприкінці: без неї частина пристроїв обрізає останній звук.
        samples = np.concatenate([samples, np.zeros(rate // 8, np.float32)]).astype(np.float32)
        with sounddevice.OutputStream(samplerate=rate, channels=1, dtype="float32", device=device) as stream:
            step = rate // 20
            silence = np.zeros((step, 1), np.float32)
            for start in range(0, len(samples), step):
                while self.paused and wanted() and not self._halt.is_set():
                    stream.write(silence)
                if self._halt.is_set() or not wanted():
                    stream.abort()
                    return
                chunk = samples[start:start + step]
                self._levels.append((time.monotonic(), float(np.sqrt(np.mean(chunk ** 2)))))
                stream.write(chunk.reshape(-1, 1))

    def stop(self) -> None:
        self.resume()
        self._halt.set()
