"""Журнал без змісту розмов: лише події, тривалості й типи помилок."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from raven import paths


def setup(verbose: bool = False) -> None:
    handler = RotatingFileHandler(paths.logs_dir() / "raven.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if verbose:
        root.addHandler(logging.StreamHandler())
    for name in ("httpx", "httpcore", "ddgs", "primp", "comtypes", "rustls", "cookie_store", "hyper_util"):
        logging.getLogger(name).setLevel(logging.WARNING)  # httpx пише адреси запитів
