"""Локальні моделі мовлення: завантаження з докачуванням і перевіркою SHA-256."""

from __future__ import annotations

import hashlib
import shutil
import tarfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from raven import paths
from raven.llm.base import ssl_context

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
# Файл у релізі автор може замінити (25.12.2026 так і сталося з Parakeet), а ревізія репозиторію незмінна.
PARAKEET = ("https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8/resolve/"
            "47ae16ffe8296c615b38407145d645adf5f9e8c0")


@dataclass(frozen=True)
class Source:
    url: str
    size: int
    sha256: str

    @property
    def name(self) -> str:
        return self.url.rsplit("/", 1)[1]


@dataclass(frozen=True)
class Model:
    key: str
    title: str
    folder_name: str
    files: tuple[str, ...]
    sources: tuple[Source, ...]

    @property
    def size(self) -> int:
        return sum(source.size for source in self.sources)

    @property
    def folder(self) -> Path:
        return paths.models_dir() / self.folder_name

    def ready(self) -> bool:
        return all((self.folder / name).is_file() for name in self.files)

    def file(self, name: str) -> str:
        return str(self.folder / name)


MODELS = {model.key: model for model in (
    Model("vad", "Виявлення голосу Silero", "silero_vad", ("silero_vad.onnx",), (
        Source(f"{RELEASES}/asr-models/silero_vad.onnx", 643854,
               "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),)),
    Model("parakeet", "Розпізнавання Parakeet v3", "sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8",
          ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt"), (
        Source(f"{PARAKEET}/encoder.int8.onnx", 653312901,
               "269c3819b33395c9a85b68afa6378d76cb52ccb2f38cb9e657285c23e0a1ebe8"),
        Source(f"{PARAKEET}/decoder.int8.onnx", 11845274,
               "0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5"),
        Source(f"{PARAKEET}/joiner.int8.onnx", 6355277,
               "cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98"),
        Source(f"{PARAKEET}/tokens.txt", 93939,
               "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"))),
    Model("moonshine", "Розпізнавання Moonshine (легка)", "sherpa-onnx-moonshine-base-uk-quantized-2026-02-27",
          ("encoder_model.ort", "decoder_model_merged.ort", "tokens.txt"), (
        Source(f"{RELEASES}/asr-models/sherpa-onnx-moonshine-base-uk-quantized-2026-02-27.tar.bz2", 111037143,
               "d8489b159afabf4cfb734002ae8a5361781ff8a381fa18d284d32d1eeb1c0376"),)),
    Model("voice", "Українські голоси", "vits-piper-uk_UA-ukrainian_tts-medium",
          ("uk_UA-ukrainian_tts-medium.onnx", "tokens.txt"), (
        Source(f"{RELEASES}/tts-models/vits-piper-uk_UA-ukrainian_tts-medium.tar.bz2", 80355083,
               "92be6ff21ebb1cbcc0c71121a6437db8d060cee5785287aaa6a19a2548f59c03"),)),
)}


class DownloadError(Exception):
    pass


def needed(settings) -> list[Model]:
    """Чого бракує для голосу з чинними налаштуваннями."""
    keys = ["vad", settings.stt_model, "voice"]
    return [MODELS[key] for key in keys if not MODELS[key].ready()]


def download(model: Model, progress: Callable[[int, int], None], cancel: threading.Event,
             client: httpx.Client | None = None) -> None:
    if model.ready():
        return
    root = paths.models_dir()
    # Недокачані частини лежать окремо для кожної моделі: однакові назви файлів не змішуються.
    parts = root / f".{model.folder_name}.parts"
    parts.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(root).free < model.size * 3:
        raise DownloadError(f"Замало місця на диску: потрібно ще {model.size * 3 // 1_000_000} МБ.")
    own = client is None
    client = client or httpx.Client(verify=ssl_context(), follow_redirects=True, timeout=30)
    before = 0
    try:
        for source in model.sources:
            _source(client, source, parts / source.name, lambda done, base=before: progress(base + done, model.size),
                    cancel)
            before += source.size
    finally:
        if own:
            client.close()
    _install(model, parts, root)


def _source(client, source: Source, target: Path, progress, cancel) -> None:
    for attempt in range(4):
        try:
            _fetch(client, source, target, progress, cancel)
            break
        except httpx.HTTPError as error:
            if attempt == 3:
                raise DownloadError("Зв'язок обірвався. Повтори: завантаження продовжиться з того ж місця.") from error
            cancel.wait(1 + attempt)
    digest = hashlib.sha256()
    with open(target, "rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    if digest.hexdigest() != source.sha256:
        target.unlink()
        raise DownloadError("Файл моделі пошкоджено або змінено на сервері. Спробуй ще раз; "
                            "якщо не допоможе, потрібна новіша версія Raven.")


def _fetch(client, source: Source, target: Path, progress, cancel) -> None:
    done = target.stat().st_size if target.exists() else 0
    if done >= source.size:
        return
    with client.stream("GET", source.url, headers={"Range": f"bytes={done}-"} if done else {}) as response:
        if response.status_code == 416:  # на сервері файл коротший за очікуваний: його замінили
            return
        if response.status_code not in (200, 206):
            raise DownloadError(f"Сервер моделей відповів помилкою {response.status_code}.")
        if response.status_code == 200:
            done = 0
        with open(target, "ab" if done else "wb") as handle:
            for block in response.iter_bytes(1 << 18):
                if cancel.is_set():
                    raise DownloadError("Завантаження зупинено.")
                handle.write(block)
                done += len(block)
                progress(done)
    if done < source.size:
        raise httpx.ReadError("incomplete")


def _install(model: Model, parts: Path, root: Path) -> None:
    """Готує теку поруч і лише тоді ставить на місце: перерване встановлення не вважається готовим."""
    staging = root / f".{model.folder_name}.new"
    shutil.rmtree(staging, ignore_errors=True)
    content = staging / model.folder_name
    content.mkdir(parents=True)
    for source in model.sources:
        if source.name.endswith(".tar.bz2"):
            with tarfile.open(parts / source.name, "r:bz2") as bundle:
                bundle.extractall(staging, filter="data")
        else:
            (parts / source.name).replace(content / source.name)
    if not all((content / name).is_file() for name in model.files):
        raise DownloadError("В архіві немає очікуваних файлів.")
    shutil.rmtree(model.folder, ignore_errors=True)
    content.replace(model.folder)
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(parts, ignore_errors=True)
