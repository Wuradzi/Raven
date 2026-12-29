"""Розпізнавання: локальна модель і Whisper через Groq, що підстраховують одна одну."""

from __future__ import annotations

import io
import logging
import threading
import time
import wave
from dataclasses import dataclass

import httpx
import numpy as np

from raven import phrases
from raven.llm.base import error_for, ssl_context
from raven.speech.models import MODELS

logger = logging.getLogger(__name__)
RATE = 16000
CLOUD_MODELS = ("whisper-large-v3", "whisper-large-v3-turbo")  # ліміти рахуються окремо
PROMPT = "Рейвен, відкрий калькулятор. Котра година? Постав таймер. Так. Ні. Дозволяю."


@dataclass(frozen=True)
class Transcript:
    text: str
    engine: str  # local | cloud | none


class LocalSTT:
    def __init__(self, model: str):
        self.model = model
        self._recognizer = None
        self._lock = threading.Lock()

    @property
    def ready(self) -> bool:
        return MODELS[self.model].ready()

    def load(self) -> None:
        with self._lock:
            if self._recognizer is not None:
                return
            import sherpa_onnx

            model = MODELS[self.model]
            if self.model == "parakeet":
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                    encoder=model.file("encoder.int8.onnx"), decoder=model.file("decoder.int8.onnx"),
                    joiner=model.file("joiner.int8.onnx"), tokens=model.file("tokens.txt"), num_threads=2,
                    model_type="nemo_transducer")
            else:
                self._recognizer = sherpa_onnx.OfflineRecognizer.from_moonshine_v2(
                    encoder=model.file("encoder_model.ort"), decoder=model.file("decoder_model_merged.ort"),
                    tokens=model.file("tokens.txt"), num_threads=2)

    def transcribe(self, samples: np.ndarray) -> str:
        self.load()
        # Тиша по краях помагає моделі з короткими «так» і «ні».
        padded = np.concatenate([np.zeros(RATE // 4, np.float32), samples, np.zeros(RATE // 2, np.float32)])
        with self._lock:
            stream = self._recognizer.create_stream()
            stream.accept_waveform(RATE, padded)
            self._recognizer.decode_stream(stream)
            return stream.result.text.strip()


class CloudSTT:
    URL = "https://api.groq.com/openai/v1/audio/transcriptions"

    def __init__(self, secrets, client: httpx.Client | None = None):
        self._secrets = secrets
        self._client = client or httpx.Client(verify=ssl_context(), timeout=httpx.Timeout(8, connect=3))
        self._blocked: dict[str, float] = {}

    def reset(self) -> None:
        self._blocked.clear()

    @property
    def ready(self) -> bool:
        now = time.monotonic()
        return bool(self._secrets.get("groq")) and any(self._blocked.get(name, 0) <= now for name in CLOUD_MODELS)

    def transcribe(self, samples: np.ndarray) -> str | None:
        """None — хмара недоступна; порожній текст — мовлення не почуто."""
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setparams((1, 2, RATE, 0, "NONE", ""))
            handle.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        for model in CLOUD_MODELS:
            if self._blocked.get(model, 0) > time.monotonic():
                continue
            try:
                response = self._client.post(
                    self.URL, headers={"Authorization": f"Bearer {self._secrets.get('groq')}"},
                    files={"file": ("speech.wav", buffer.getvalue(), "audio/wav")},
                    data={"model": model, "language": "uk", "temperature": "0", "prompt": PROMPT,
                          "response_format": "json"})
            except httpx.HTTPError as error:
                logger.info("cloud stt network: %s", type(error).__name__)
                self._blocked.update({name: time.monotonic() + 15 for name in CLOUD_MODELS})
                return None
            if response.status_code == 200:
                text = str(response.json().get("text", "")).strip()
                return "" if phrases.plain(text) == phrases.plain(PROMPT) else text
            error = error_for(response, "Groq")
            logger.info("cloud stt %s: %s", model, error.kind)
            self._blocked[model] = time.monotonic() + (error.retry_after or (600 if error.kind == "auth" else 20))
        return None


class Recognizer:
    """Слово активації завжди шукає локальна модель: сторонні розмови не йдуть у хмару."""

    def __init__(self, settings, secrets, local: LocalSTT | None = None, cloud: CloudSTT | None = None):
        self._settings = settings
        self.cloud = cloud or CloudSTT(secrets)
        self._local = local or LocalSTT(settings().stt_model)

    @property
    def local(self) -> LocalSTT:
        if self._local.model != self._settings().stt_model:
            self._local = LocalSTT(self._settings().stt_model)
        return self._local

    def hear(self, samples: np.ndarray) -> str:
        return self.local.transcribe(samples) if self.local.ready else ""

    def refine(self, samples: np.ndarray, heard: str) -> Transcript:
        """Остаточний текст адресованої репліки."""
        engine = self._settings().stt_engine
        if engine != "local" and self.cloud.ready:
            text = self.cloud.transcribe(samples)
            if text and phrases.looks_like_speech(text):
                return Transcript(text, "cloud")
        # Хмара недоступна або повернула шум: краще локальний текст, ніж «не розчув».
        if heard and phrases.looks_like_speech(heard):
            return Transcript(heard, "local")
        return Transcript("", "none")
