"""Точка входу: вікно, текстовий режим або самоперевірка встановленої програми."""

from __future__ import annotations

import argparse
import multiprocessing
import sys


def main() -> int:
    multiprocessing.freeze_support()
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    from raven import __version__

    parser = argparse.ArgumentParser(prog="raven", description="Raven — голосовий асистент")
    parser.add_argument("--version", action="version", version=f"Raven {__version__}")
    parser.add_argument("--text", action="store_true", help="розмова в терміналі без вікна")
    parser.add_argument("--selftest", metavar="ФАЙЛ", nargs="?", const="-", help="перевірити встановлену програму")
    parser.add_argument("--download-models", action="store_true", help="завантажити локальні моделі мовлення")
    parser.add_argument("--hidden", action="store_true", help="запустити згорнутим у трей")
    options = parser.parse_args()

    if options.selftest:
        from raven.selftest import run

        return run(options.selftest)
    from raven import logs

    logs.setup()
    if options.download_models:
        from raven.cli import download_models

        return download_models()
    if options.text:
        from raven.cli import chat

        return chat()
    from raven.ui.app import run as run_ui

    return run_ui(hidden=options.hidden)


if __name__ == "__main__":
    sys.exit(main())
