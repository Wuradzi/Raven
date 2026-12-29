"""Програми: зберігання, зміни, дозвіл на запуск і сам запуск справжнім Python."""

import sys
import time

import pytest
from conftest import Bench, call

from raven import programs as module
from raven.programs import ProgramError, Programs, digest, missing_modules, mode, warnings


@pytest.fixture
def programs(tmp_path):
    value = Programs(tmp_path / "Програми")
    yield value
    value.stop()


def start(programs, code, name="проба"):
    path = programs.create(name, code, "python")
    return programs.run(path, digest(path.read_text(encoding="utf-8")))


# --- файли ---
def test_edit_keeps_versions_and_undo_walks_back(programs):
    path = programs.create("Лічильник", "x = 1\nprint(x)\n", "python")
    programs.edit("лічильник", "x = 1", "x = 2", None)
    programs.edit("", None, None, "print('нове')")
    assert path.read_text(encoding="utf-8") == "print('нове')\n"
    assert programs.undo()[1] == "x = 2\nprint(x)\n"
    assert programs.undo()[1] == "x = 1\nprint(x)\n"
    with pytest.raises(ProgramError, match="Попередньої"):
        programs.undo()


def test_versions_survive_a_coarse_clock(programs, monkeypatch):
    """Windows у CI: дві зміни за один такт годинника лишали тільки одну попередню версію."""
    monkeypatch.setattr("time.time_ns", lambda: 1)
    programs.create("x", "print(0)", "python")
    for number in range(1, 5):
        programs.edit("x", None, None, f"print({number})")
    assert [programs.undo("x")[1] for _ in range(4)] == [f"print({number})\n" for number in (3, 2, 1, 0)]


def test_nothing_is_overwritten_or_broken(programs):
    path = programs.create("гра", "print(1)", "python")
    with pytest.raises(ProgramError, match="уже є"):
        programs.create("гра", "print(2)", "python")
    with pytest.raises(ProgramError, match="Синтаксична помилка у рядку 1"):
        programs.edit("гра", None, None, "print(")
    with pytest.raises(ProgramError, match="трапляється 2"):
        programs.edit("гра", None, None, "a = 1\nb = 1") and programs.edit("гра", "= 1", "= 2", None)
    assert path.exists()


def test_name_cannot_leave_the_folder(programs):
    path = programs.create("../../.zshrc", "print(1)", "python")
    assert path.parent == programs.folder


def test_find_by_inflected_name_and_ambiguity(programs):
    programs.create("простий калькулятор", "print(1)", "python")
    time.sleep(0.02)
    programs.create("годинник", "print(1)", "python")
    assert programs.find("калькулятора").stem == "простий калькулятор"
    assert programs.find().stem == "годинник"
    with pytest.raises(ProgramError, match="Є:"):
        programs.find("тетріс")


# --- що помічає перевірка ---
@pytest.mark.parametrize(("code", "expected"), [
    ("print(2 + 2)", []), ("import shutil\nshutil.rmtree('x')", ["видаляє файли"]),
    ("from pathlib import Path\nPath('a').unlink()", ["видаляє файли"]), ("open('a', 'w')", ["записує файли"]),
    ("open('a')", []), ("import urllib.request", ["звертається до інтернету"]),
    ("import os\nos.system('ls')", ["запускає інші програми"]), ("eval('1')", ["може виконувати довільний код"]),
    ("items = []\nitems.remove(1)", [])])
def test_warnings(code, expected):
    assert warnings(code) == expected


def test_modes_and_foreign_modules():
    assert mode("name = input()") == "terminal"
    assert mode("import tkinter as tk") == "window"
    assert mode("print(1)") == "capture"
    assert missing_modules("import json, pygame\nfrom requests import get") == ["pygame", "requests"]


# --- запуск справжнім Python ---
def test_output_is_captured(programs):
    run = start(programs, "import math\nprint('Привіт', round(math.pi, 2))\nexit()")
    assert run.output == "Привіт 3.14\n" and not run.failed


def test_error_is_clear_and_remembered(programs):
    run = start(programs, "def f():\n    return 1 / 0\nf()")
    assert run.failed and "ZeroDivisionError" in run.text
    assert "line 2" in run.output and "runner.py" not in run.output
    assert "ZeroDivisionError" in programs.read()[2]


def test_program_gets_no_keys(programs, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "secret")
    code = "import os\nprint([k for k in os.environ if 'KEY' in k or k.startswith('RAVEN')])"
    assert start(programs, code).output == "[]\n"


def test_long_program_keeps_running_until_stopped(programs, monkeypatch):
    monkeypatch.setattr(module, "WAIT_SECONDS", 1)
    run = start(programs, "import time\nprint('старт', flush=True)\ntime.sleep(60)")
    assert "ще працює" in run.text and run.output == "старт\n"
    assert programs.stop() == ["проба"] and programs.stop() == []


def test_changed_program_needs_new_permission(programs):
    path = programs.create("проба", "print(1)", "python")
    allowed = digest(path.read_text(encoding="utf-8"))
    path.write_text("print('інше')", encoding="utf-8")
    with pytest.raises(ProgramError, match="змінилася"):
        programs.run(path, allowed)


@pytest.mark.skipif(sys.platform == "win32", reason="перевіряє сценарій термінала macOS і Linux")
def test_interactive_program_opens_terminal(programs, monkeypatch):
    opened = []
    monkeypatch.setattr(programs, "_terminal", opened.append)
    assert "термінала" in start(programs, "print(input())").text and len(opened) == 1


# --- розмова ---
def test_write_run_fix_dialogue(run):
    bench = Bench([call("write_program", name="сума", code="print(2 + '2')")], "Написав програму «сума».",
                  [call("run_program")], [call("read_program")],
                  [call("edit_program", old_text="2 + '2'", new_text="2 + 2", code="")], "Виправив.", [call("run_program")])

    async def scenario():
        await bench.ask("Напиши програму, що рахує суму")
        assert await bench.ask("Запусти") == "Запустити «сума»?"
        failed = await bench.ask("Так")
        assert "TypeError" in failed and failed.endswith("Виправити?")
        assert await bench.ask("Так") == "Виправив."
        await bench.ask("Запусти ще раз")
        return await bench.ask("Так, запускай")

    assert run(scenario()) == "Програма «сума» виконалася. Ось результат: 4"
    shown = [event.text for event in bench.events if event.kind == "display"]
    assert "print(2 + '2')" in shown[0] and "```" in shown[0]
    spoken = " ".join(event.text for event in bench.events if event.kind == "sentence")
    assert "print(" not in spoken


def test_refused_program_does_not_run(run, tmp_path):
    marker = tmp_path / "слід"
    code = f"open({str(marker)!r}, 'w').write('x')"
    bench = Bench([call("write_program", name="слід", code=code)], [call("run_program")])

    async def scenario():
        question = await bench.ask("Напиши й запусти")
        await bench.ask("Ні")
        return question

    assert "записує файли" in run(scenario())
    assert not marker.exists()


def test_syntax_error_returns_to_model_before_saving(run):
    bench = Bench([call("write_program", name="x", code="def f(:")], [call("write_program", name="x", code="print(1)")],
                  "Є.")
    run(bench.ask("Напиши"))
    assert "Синтаксична помилка" in bench.router.requests[1][0][-1]["content"]
    assert len(bench.programs.list()) == 1


def test_foreign_library_is_reported_instead_of_question(run):
    bench = Bench([call("write_program", name="гра", code="import pygame")], [call("run_program")], "Перепишу без pygame.")
    assert run(bench.ask("Напиши гру й запусти")) == "Перепишу без pygame."
    assert bench.assistant.pending is None


def test_indentation_survives(run):
    bench = Bench([call("write_program", name="x", code="if True:\n    a = 1\n    print(a)")],
                  [call("edit_program", old_text="    a = 1\n", new_text="")], "Прибрав.")
    run(bench.ask("Напиши і зміни"))
    assert bench.programs.read()[1] == "if True:\n    print(a)\n"


def test_html_opens_in_browser(run):
    bench = Bench([call("write_program", name="сайт", code="<h1>Привіт</h1>", language="html")], [call("run_program")])

    async def scenario():
        assert "браузері" in await bench.ask("Зроби сайт і відкрий")
        await bench.ask("Так")

    run(scenario())
    assert bench.system.log[0][0] == "url" and bench.system.log[0][1].startswith("file:")


def test_prompt_lists_programs(run):
    bench = Bench("Ок.")
    bench.programs.create("тетріс", "print(1)", "python")
    run(bench.ask("Привіт"))
    assert "тетріс.py" in bench.router.requests[0][0][0]["content"]


def test_windowed_program_without_window_library(run, monkeypatch):
    bench = Bench([call("write_program", name="вікно", code="import tkinter")], [call("run_program")], "Зроблю сторінкою.")
    monkeypatch.setattr(bench.programs, "_windows", lambda: False)
    assert run(bench.ask("Напиши з вікном і запусти")) == "Зроблю сторінкою."
    assert "HTML" in bench.router.requests[1][0][-1]["content"] and bench.assistant.pending is None
