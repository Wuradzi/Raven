"""Нагадування, таймери, пам'ять, обчислення."""

from __future__ import annotations

import ast
import math
import operator
import time
from datetime import datetime, timedelta

from raven.tools.base import Context, Risk, Tool, ToolError
from raven.tools.computer import integer, text

REPEAT_WORDS = {"none": "", "daily": ", щодня", "weekdays": ", у будні", "weekly": ", щотижня"}
WEEKDAYS = ("понеділок", "вівторок", "середа", "четвер", "п'ятниця", "субота", "неділя")
MONTHS = ("січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня",
          "листопада", "грудня")


def when(moment: float, now: datetime | None = None) -> str:
    now = now or datetime.now()
    value = datetime.fromtimestamp(moment)
    days = (value.date() - now.date()).days
    day = {0: "сьогодні", 1: "завтра", 2: "післязавтра"}.get(days, f"{value.day} {MONTHS[value.month - 1]}")
    return f"{day} о {value:%H:%M}"


def duration(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    minutes, rest = divmod(rest, 60)
    return " ".join(f"{amount} {unit}" for amount, unit in ((hours, "год"), (minutes, "хв"), (rest, "с")) if amount)


OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
             ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}
FUNCTIONS = {"sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan, "log": math.log,
             "log10": math.log10, "exp": math.exp, "abs": abs, "round": round, "radians": math.radians}


def evaluate(expression: str) -> float:
    """Арифметика без eval: дозволено лише числа, дії та перелічені функції."""
    def visit(node):
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
            base, power = visit(node.left), visit(node.right)
            if abs(power) > 1000 or abs(base) > 1e100:
                raise ToolError("Завелике число.")
            return base ** power
        if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
            return OPERATORS[type(node.op)](visit(node.left), visit(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in OPERATORS:
            return OPERATORS[type(node.op)](visit(node.operand))
        if isinstance(node, ast.Name) and node.id in ("pi", "e"):
            return getattr(math, node.id)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS
                and not node.keywords):
            return FUNCTIONS[node.func.id](*map(visit, node.args))
        raise ToolError("Такий вираз я не обчислюю.")

    if len(expression) > 300:
        raise ToolError("Задовгий вираз.")
    try:
        value = visit(ast.parse(expression.replace("^", "**").replace("×", "*").replace("÷", "/"), mode="eval"))
        if isinstance(value, complex) or not math.isfinite(value):
            raise ToolError("Результат не є звичайним числом.")
        return value
    except ZeroDivisionError:
        raise ToolError("На нуль ділити не можна.") from None
    except (SyntaxError, ValueError, OverflowError, TypeError, RecursionError):
        raise ToolError("Не вдалося обчислити вираз.") from None


def planner_tools(context: Context) -> list[Tool]:
    store, memory = context.store, context.memory

    def set_timer(seconds: int, label: str = "") -> str:
        store.add_reminder(label or "Час вийшов", time.time() + seconds, kind="timer")
        return f"Таймер на {duration(seconds)} запущено."

    def set_reminder(text: str, at: str, repeat: str = "none") -> str:
        try:
            moment = datetime.fromisoformat(at)
        except ValueError:
            raise ToolError("at має бути місцевим часом у форматі 2026-12-31T18:30.") from None
        moment = moment.astimezone() if moment.tzinfo else moment
        now = datetime.now(moment.tzinfo)
        if moment <= now:
            raise ToolError(f"Цей час уже минув; зараз {now:%Y-%m-%dT%H:%M}. Уточни час у користувача.")
        if moment > now + timedelta(days=3660):
            raise ToolError("Це задалеко в майбутньому.")
        item = store.add_reminder(text, moment.timestamp(), repeat)
        return f"Нагадаю {when(item.due)}{REPEAT_WORDS[repeat]}: {text}."

    def list_reminders() -> str:
        items = store.reminders()
        return "\n".join(f"#{item.id}: {when(item.due)}{REPEAT_WORDS[item.repeat]} — {item.text}"
                         for item in items) or "Нагадувань і таймерів немає."

    def cancel_question(arguments: dict) -> str:
        item = next((item for item in store.reminders() if item.id == arguments["id"]), None)
        if item is None:
            raise ToolError("Нагадування з таким номером немає; перевір list_reminders.")
        return f"Скасувати «{item.text}», {when(item.due)}?"

    def cancel_reminder(id: int) -> str:  # noqa: A002 — назва аргументу в схемі
        if not store.cancel_reminder(id):
            raise ToolError("Цього нагадування вже немає.")
        return "Скасував."

    def remember(fact: str) -> str:
        try:
            return memory.remember(fact)
        except ValueError as error:
            raise ToolError(str(error)) from error

    def forget_question(arguments: dict) -> str:
        found = memory.matching(arguments["query"])
        if not found:
            raise ToolError("У пам'яті немає такого запису.")
        arguments["query"] = "\n".join(found)
        return "Забути: " + "; ".join(f"«{item}»" for item in found) + "?"

    def forget(query: str) -> str:
        return "Забув." if memory.forget(query.split("\n")) else "Цього запису вже немає."

    def calculate(expression: str) -> str:
        value = evaluate(expression)
        return f"{value:.12g}" if isinstance(value, float) else str(value)

    return [
        Tool("set_timer", "Запустити таймер на відносний час: «через 10 хвилин», «за годину».", set_timer,
             {"seconds": integer("Тривалість у секундах", 1, 7 * 86400),
              "label": text("Що нагадати, коли час вийде")}, ("seconds",), Risk.ACT),
        Tool("set_reminder", "Нагадати в певний день і час.", set_reminder,
             {"text": text("Що нагадати"), "at": text("Місцевий час, ISO 8601, наприклад 2026-12-31T18:30"),
              "repeat": text("Повторення", enum=list(REPEAT_WORDS))}, ("text", "at"), Risk.ACT),
        Tool("list_reminders", "Показати всі нагадування й таймери з номерами.", list_reminders),
        Tool("cancel_reminder", "Скасувати нагадування або таймер за номером із list_reminders.", cancel_reminder,
             {"id": integer("Номер", 1, 10**9)}, ("id",), Risk.CONFIRM, cancel_question),
        Tool("remember", "Записати факт у постійну пам'ять. Лише коли користувач прямо просить запам'ятати.",
             remember, {"fact": text("Факт одним реченням")}, ("fact",), Risk.ACT),
        Tool("forget", "Видалити факт із постійної пам'яті.", forget,
             {"query": text("Ключові слова факту так, як вони записані в пам'яті")}, ("query",), Risk.CONFIRM,
             forget_question),
        Tool("calculate", "Точно обчислити вираз. Використовуй для будь-якої нетривіальної арифметики.", calculate,
             {"expression": text("Наприклад (12.5*3)/2 або sqrt(2)")}, ("expression",)),
    ]
