"""Термінальний режим: та сама програма без вікна."""

from __future__ import annotations

import sys
import threading

from raven.assistant import Event


def download_models() -> int:
    from raven.settings import SettingsStore
    from raven.speech.models import DownloadError, download, needed

    for model in needed(SettingsStore().current):
        def progress(done: int, total: int, title: str = model.title) -> None:
            print(f"\r{title}: {done * 100 // total}%", end="", flush=True)

        try:
            download(model, progress, threading.Event())
        except DownloadError as error:
            print(f"\n{error}", file=sys.stderr)
            return 1
        print(f"\r{model.title}: готово")
    return 0


def chat() -> int:
    from raven.service import Service

    finished = threading.Event()
    fresh = True

    def show(event: Event) -> None:
        nonlocal fresh
        if event.kind == "delta":
            print(event.text, end="", flush=True)
            fresh = False
        elif event.kind == "reply":
            print(event.text if fresh else "")
            fresh = True
        elif event.kind == "display":
            print(event.text)
        elif event.kind == "status":
            print(f"[{event.text}…]")
        elif event.kind == "sources":
            print("\n" + "\n".join(f"  {title}: {url}" for title, url in event.data))
        elif event.kind == "reminder":
            print(f"\n⏰ {event.text}")
        elif event.kind == "state" and event.text == "idle":
            finished.set()

    service = Service(show, audio=False)
    print("Raven слухає. Порожній рядок — вихід.")
    try:
        while text := input("> ").strip():
            finished.clear()
            service.ask(text)
            finished.wait()
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        service.close()
    return 0
