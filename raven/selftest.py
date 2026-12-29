"""Самоперевірка встановленої програми: чи все потрібне потрапило в пакет і працює на цій системі.

Не чіпає даних користувача, мікрофона й ключів.
Моделі бере з `RAVEN_MODELS`, якщо вказано. Результат — JSON, код виходу 0 або 1.
"""

from __future__ import annotations

import asyncio
import json
import os
import platform
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from raven import __version__


def _interface() -> str:
    from raven.assistant import Event
    from raven.service import Service
    from raven.ui.app import create_qt
    from raven.ui.dialogs import SettingsDialog, Wizard
    from raven.ui.window import MainWindow

    qt = create_qt()
    service = Service(lambda event: None, audio=False)
    try:
        window = MainWindow(service)
        window.show()
        window.on_event(Event("delta", "Перевірка"))
        SettingsDialog(service, window)
        Wizard(service, window)
        qt.processEvents()
        assert not window.grab().isNull()
        return f"платформа Qt: {qt.platformName()}"
    finally:
        service.close()


def _system() -> str:
    from raven import system

    current = system.current()
    return f"{current.title}: {', '.join(sorted(current.features))}; програм знайдено: {len(current.apps())}"


def _speech_library() -> str:
    import sherpa_onnx

    sherpa_onnx.VadModelConfig()
    return getattr(sherpa_onnx, "__version__", "завантажено")


def _speech_models() -> str:
    """Повне коло «текст → голос → текст», якщо моделі вже є."""
    from raven.speech.audio import resample
    from raven.speech.models import MODELS
    from raven.speech.stt import LocalSTT
    from raven.speech.tts import Voice

    if not (MODELS["voice"].ready() and MODELS["parakeet"].ready()):
        return "пропущено: моделі ще не завантажено"
    samples, rate = Voice().synthesize("Яка погода завтра в Луцьку?")
    text = LocalSTT("parakeet").transcribe(resample(samples, rate, 16000))
    assert "погода" in text.lower(), text
    return text


def _audio() -> str:
    import sounddevice

    return f"{sounddevice.get_portaudio_version()[1]}; пристроїв: {len(sounddevice.query_devices())}"


def _network() -> str:
    from raven.llm.base import http_client

    address = "api.open-meteo.com"

    async def check() -> int:
        async with http_client() as client:
            return (await client.get(f"https://{address}/v1/forecast?latitude=50.7&longitude=25.3")).status_code

    try:
        status = asyncio.run(check())
    except Exception as error:
        raise AssertionError(f"{type(error).__name__}; {_diagnose(address)}") from error
    assert status == 200, f"HTTP {status}"
    return "TLS працює"


def _diagnose(address: str) -> str:
    """На якому кроці зникає зв'язок: адреса, TCP чи TLS."""
    import socket
    import ssl

    steps = [f"сертифікати {ssl.get_default_verify_paths().cafile}"]
    for host in (address, "github.com"):
        for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
            step, started = "TCP", time.monotonic()
            try:
                with socket.socket(item[0], item[1]) as raw:
                    raw.settimeout(4)
                    raw.connect(item[4])
                    step = "TLS"
                    with ssl.create_default_context().wrap_socket(raw, server_hostname=host):
                        step = "готово"
                result = step
            except OSError as error:
                result = f"{step} {type(error).__name__}"
            steps.append(f"{host} {item[0].name} {result} {time.monotonic() - started:.1f}s")
    return "; ".join(steps)


def _search() -> str:
    from ddgs.engines import ENGINES

    assert ENGINES["text"], "немає пошукових модулів"
    return f"пошукових модулів: {len(ENGINES['text'])}"


def _programs() -> str:
    """Вбудований Python справді запускає програму і має повну стандартну бібліотеку."""
    from raven.programs import Programs, digest

    code = ("import csv, decimal, difflib, json, random, sqlite3, statistics, sys\n"
            "import unittest, xml.etree.ElementTree, http.server, email.mime.text, zoneinfo\n"
            "try:\n    import tkinter\n    window = tkinter.TkVersion\nexcept ImportError:\n    window = 'немає'\n"
            "print('Привіт', sys.version.split()[0], 'tkinter', window)\n")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        programs = Programs(Path(folder))
        path = programs.create("перевірка", code, "python")
        run = programs.run(path, digest(path.read_text(encoding="utf-8")))
    assert not run.failed and run.output.startswith("Привіт"), run.output or run.text
    return run.output.strip()


def _documents() -> str:
    import pypdf

    return f"pypdf {pypdf.__version__}"


def _keychain() -> str:
    from raven.settings import Secrets

    class Probe(Secrets):
        SERVICE = "Raven-selftest"  # окремо від справжніх ключів

    Probe().set("groq", "probe")
    try:
        assert Probe().get("groq") == "probe", "записане не прочиталося"
    finally:
        Probe().set("groq", "")
    return Probe().location.split(" /")[0]


CHECKS: dict[str, Callable[[], str]] = {
    "interface": _interface, "system": _system, "speech_library": _speech_library, "speech_models": _speech_models,
    "audio": _audio, "network": _network, "search": _search, "documents": _documents, "programs": _programs,
    "keychain": _keychain}


def run(target: str) -> int:
    results = {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as home:
        os.environ["RAVEN_HOME"] = home
        for name, check in CHECKS.items():
            started = time.monotonic()
            try:
                results[name] = {"ok": True, "detail": check()}
            except BaseException as error:
                results[name] = {"ok": False, "detail": f"{type(error).__name__}: {error}"[:900]}
            results[name]["seconds"] = round(time.monotonic() - started, 2)
    ok = all(item["ok"] for item in results.values())
    report = json.dumps({"ok": ok, "version": __version__, "platform": platform.platform(),
                         "frozen": bool(getattr(sys, "frozen", False)), "checks": results}, ensure_ascii=False, indent=2)
    if target == "-":
        print(report)
    else:  # віконна програма Windows не має консолі
        Path(target).write_text(report, encoding="utf-8")
    return 0 if ok else 1
