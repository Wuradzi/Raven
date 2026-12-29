"""Виконує програму користувача в окремому процесі вбудованим Python.

Не імпортує решти Raven. У зібраній версії це окремий файл `raven-python`.
Виклик: raven-python [--pause] шлях.py
"""

import builtins
import os
import runpy
import sys
import traceback


def main() -> int:
    arguments = sys.argv[1:]
    pause = arguments[:1] == ["--pause"]
    script = arguments[1 if pause else 0]
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    builtins.exit = builtins.quit = sys.exit  # у зібраному Python їх немає, а в прикладах вони часті
    sys.argv = [script]
    if not getattr(sys, "frozen", False):  # у зібраній версії цей шлях веде до самої стандартної бібліотеки
        own = os.path.dirname(os.path.abspath(__file__))
        sys.path[:] = [item for item in sys.path if item and os.path.abspath(item) != own]
    code = 0
    try:
        runpy.run_path(script, run_name="__main__")
    except SystemExit as stop:
        if isinstance(stop.code, str):
            print(stop.code, file=sys.stderr)
        code = stop.code if isinstance(stop.code, int) else int(stop.code is not None)
    except KeyboardInterrupt:
        code = 130
    except BaseException as error:
        # Рядки самого запускача лише заважають знайти помилку в програмі.
        frames = [frame for frame in traceback.extract_tb(error.__traceback__) if frame.filename == script]
        print("Traceback (most recent call last):", file=sys.stderr)
        print("".join(traceback.format_list(frames)) + "".join(traceback.format_exception_only(error)), end="",
              file=sys.stderr)
        code = 1
    if pause:
        try:
            input("\nНатисни Enter, щоб закрити…")
        except (EOFError, KeyboardInterrupt):
            pass
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
