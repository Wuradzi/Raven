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

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download"


@dataclass(frozen=True)
class Model:
    key: str
    title: str
    path: str
    size: int
    sha256: str
    files: tuple[str, ...]

    @property
    def folder_name(self) -> str:
        return self.path.rsplit("/", 1)[1].removesuffix(".tar.bz2").removesuffix(".onnx")

    @property
    def folder(self) -> Path:
        return paths.models_dir() / self.folder_name

    def ready(self) -> bool:
        return all((self.folder / name).is_file() for name in self.files)

    def file(self, name: str) -> str:
        return str(self.folder / name)


MODELS = {model.key: model for model in (
    Model("vad", "Виявлення голосу Silero", "asr-models/silero_vad.onnx", 643854,
          "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6", ("silero_vad.onnx",)),
    Model("parakeet", "Розпізнавання Parakeet v3", "asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2",
          488251891, "a2bc508667e1016024d4a335627c1f3d866a0b9e70a2279fed299b18e756e3d1",
          ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")),
    Model("moonshine", "Розпізнавання Moonshine (легка)",
          "asr-models/sherpa-onnx-moonshine-base-uk-quantized-2026-02-27.tar.bz2", 111037143,
          "d8489b159afabf4cfb734002ae8a5361781ff8a381fa18d284d32d1eeb1c0376",
          ("encoder_model.ort", "decoder_model_merged.ort", "tokens.txt")),
    Model("voice", "Українські голоси", "tts-models/vits-piper-uk_UA-ukrainian_tts-medium.tar.bz2", 80355083,
          "92be6ff21ebb1cbcc0c71121a6437db8d060cee5785287aaa6a19a2548f59c03",
          ("uk_UA-ukrainian_tts-medium.onnx", "tokens.txt")),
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
    archive = root / (model.path.rsplit("/", 1)[1] + ".part")
    if shutil.disk_usage(root).free < model.size * 3:
        raise DownloadError(f"Замало місця на диску: потрібно ще {model.size * 3 // 1_000_000} МБ.")
    own = client is None
    client = client or httpx.Client(verify=ssl_context(), follow_redirects=True, timeout=30)
    try:
        for attempt in range(4):
            try:
                _fetch(client, model, archive, progress, cancel)
                break
            except httpx.HTTPError as error:
                if attempt == 3:
                    raise DownloadError("Зв'язок обірвався. Повтори: завантаження продовжиться з того ж місця.") \
                        from error
                cancel.wait(1 + attempt)
    finally:
        if own:
            client.close()
    digest = hashlib.sha256()
    with open(archive, "rb") as handle:
        while block := handle.read(1 << 20):
            digest.update(block)
    if digest.hexdigest() != model.sha256:
        archive.unlink()
        raise DownloadError("Файл пошкоджено під час завантаження. Спробуй ще раз.")
    _install(model, archive, root)


def _fetch(client, model: Model, archive: Path, progress, cancel) -> None:
    done = archive.stat().st_size if archive.exists() else 0
    if done >= model.size:
        return
    with client.stream("GET", f"{BASE}/{model.path}", headers={"Range": f"bytes={done}-"} if done else {}) as response:
        if response.status_code not in (200, 206):
            raise DownloadError(f"Сервер моделей відповів помилкою {response.status_code}.")
        if response.status_code == 200:
            done = 0
        with open(archive, "ab" if done else "wb") as handle:
            for block in response.iter_bytes(1 << 18):
                if cancel.is_set():
                    raise DownloadError("Завантаження зупинено.")
                handle.write(block)
                done += len(block)
                progress(done, model.size)
    if done < model.size:
        raise httpx.ReadError("incomplete")


def _install(model: Model, archive: Path, root: Path) -> None:
    """Розпаковує поруч і лише тоді ставить на місце: перерване встановлення не вважається готовим."""
    staging = root / f".{model.folder_name}.new"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    if model.path.endswith(".tar.bz2"):
        with tarfile.open(archive, "r:bz2") as bundle:
            bundle.extractall(staging, filter="data")
        content = staging / model.folder_name
    else:
        content = staging
        shutil.copyfile(archive, staging / model.files[0])
    if not all((content / name).is_file() for name in model.files):
        raise DownloadError("В архіві немає очікуваних файлів.")
    shutil.rmtree(model.folder, ignore_errors=True)
    content.replace(model.folder)
    shutil.rmtree(staging, ignore_errors=True)
    archive.unlink(missing_ok=True)
