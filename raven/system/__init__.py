"""Керування операційною системою. Кожна платформа оголошує лише те, що справді вміє."""

from __future__ import annotations

import sys

from raven.system.base import ActionError, System


def current() -> System:
    if sys.platform == "darwin":
        from raven.system.macos import MacOS

        return MacOS()
    if sys.platform == "win32":
        from raven.system.windows import Windows

        return Windows()
    from raven.system.linux import Linux

    return Linux()


__all__ = ["ActionError", "System", "current"]
