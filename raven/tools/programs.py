"""Інструменти, якими модель пише, змінює й запускає програми."""

from __future__ import annotations

import functools

from raven.programs import ProgramError, Programs, check, digest, warnings
from raven.tools.base import Context, Result, Risk, Tool, ToolError
from raven.tools.computer import guarded, text

NAME = "Коротка назва програми, наприклад «калькулятор». Не вказуй, якщо йдеться про останню"


def _absent(names: list[str]) -> str:
    if names == ["tkinter"]:
        return "у цій збірці немає бібліотеки вікон tkinter. Зроби програму сторінкою HTML."
    return f"у вбудованому Python немає бібліотек {', '.join(names)}. Перепиши її на стандартній бібліотеці."


def explained(function):
    @functools.wraps(function)
    def call(*positional, **arguments):
        try:
            return function(*positional, **arguments)
        except ProgramError as error:
            raise ToolError(str(error)) from error
        except OSError as error:
            raise ToolError("Немає доступу до теки програм.") from error
    return call


def program_tools(context: Context) -> list[Tool]:
    programs: Programs = context.programs

    def show(path, code: str) -> str:
        return f"{path.name}\n```\n{code.rstrip()}\n```"

    @explained
    def write_program(name: str, code: str, language: str = "python") -> Result:
        if language == "python":
            check(code, language)
            if missing := programs.unavailable(code):  # не лишаємо в теці програму, яка не запуститься
                raise ToolError(_absent(missing))
        path = programs.create(name, code, language)
        return Result(f"Зберіг «{path.stem}», код на екрані.", display=show(path, code))

    @explained
    def read_program(name: str = "") -> Result:
        path, code, output = programs.read(name)
        return Result(f"Програма «{path.stem}»:\n{code}" + (f"\nВивід останнього запуску:\n{output}" if output else ""),
                      untrusted=True)

    @explained
    def edit_program(name: str = "", old_text: str | None = None, new_text: str | None = None,
                     code: str | None = None) -> Result:
        # Моделі інколи заповнюють непотрібні поля порожнім текстом.
        path, result = programs.edit(name, old_text or None, new_text, code or None)
        return Result(f"Змінив «{path.stem}». Попередню версію збережено, новий код уже на екрані.",
                      display=show(path, result))

    @explained
    def undo_program(name: str = "") -> Result:
        path, code = programs.undo(name)
        return Result(f"Повернув попередню версію «{path.stem}».", display=show(path, code))

    @explained
    def list_programs() -> str:
        return "\n".join(item.name for item in programs.list()[:40]) or "Програм ще немає."

    @explained
    def run_question(arguments: dict) -> str:
        path, code, _ = programs.read(arguments.get("name", ""))
        arguments.update(name=path.name, digest=digest(code))
        if path.suffix != ".py":
            return f"Відкрити «{path.stem}» у браузері?"
        if missing := programs.unavailable(code):
            raise ToolError(_absent(missing))
        found = warnings(code)
        return f"Запустити «{path.stem}»?" + (f" Вона {', '.join(found)}." if found else "")

    @explained
    def run_program(name: str, digest: str) -> Result:
        path = programs.find(name)
        if path.suffix != ".py":
            context.system.open_url(path.resolve().as_uri())
            return Result(f"Відкрив «{path.stem}» у браузері.")
        run = programs.run(path, digest)
        shown = f"Вивід програми:\n```\n{run.output.rstrip()}\n```" if run.output.strip() else ""
        lines = run.output.strip().splitlines()
        # Короткий результат приємно почути, довгий лише показуємо.
        brief = "" if run.failed or not lines else (
            " Ось результат: " + " ".join(lines) if len(run.output) <= 200 and len(lines) <= 4 else " Вивід на екрані.")
        return Result(run.text + brief, untrusted=bool(run.output), display=shown)

    @explained
    def stop_program() -> str:
        stopped = programs.stop()
        return f"Зупинив: {', '.join(stopped)}." if stopped else "Жодна програма зараз не працює."

    @explained
    def open_program(name: str = "") -> str:
        path = programs.find(name)
        context.system.edit_text(path)
        return f"Відкрив код «{path.stem}» у текстовому редакторі."

    def raw(description: str) -> dict:
        return {"type": "string", "description": description, "raw": True}

    return [
        Tool("write_program", "Написати й зберегти нову програму. Повний робочий код лише на стандартній бібліотеці Python "
             "(вікна — tkinter) або одна сторінка HTML із CSS і JavaScript для сайтів та ігор у браузері.", write_program,
             {"name": text(NAME), "code": raw("Увесь код"), "language": text("Мова", enum=["python", "html"])},
             ("name", "code"), Risk.ACT, workspace=True, status="Пишу програму"),
        Tool("read_program", "Прочитати код програми та вивід останнього запуску. Роби це перед кожною зміною.",
             read_program, {"name": text(NAME)}),
        Tool("edit_program", "Змінити наявну програму: заміни точний уривок (old_text → new_text) або передай увесь новий "
             "code, якщо змін багато.", edit_program,
             {"name": text(NAME), "old_text": raw("Точний уривок із програми з відступами; має траплятися один раз"),
              "new_text": raw("На що замінити"), "code": raw("Увесь новий код замість уривків")}, (), Risk.ACT,
             workspace=True, status="Змінюю програму"),
        Tool("undo_program", "Повернути попередню версію програми.", undo_program, {"name": text(NAME)}, (), Risk.ACT,
             workspace=True),
        Tool("run_program", "Запустити програму або відкрити сторінку HTML.", run_program, {"name": text(NAME)}, (),
             Risk.CONFIRM, run_question, status="Запускаю програму"),
        Tool("stop_program", "Зупинити запущені програми.", stop_program, risk=Risk.ACT, workspace=True),
        Tool("open_program", "Відкрити код програми в текстовому редакторі, щоб користувач змінив його сам.",
             guarded(open_program), {"name": text(NAME)}, (), Risk.ACT),
        Tool("list_programs", "Перелічити збережені програми.", list_programs),
    ]
