"""Точний час і дата з годинника пристрою: лише читання, без мовної моделі."""
from __future__ import annotations

import re
from datetime import datetime

from core.models import SkillResult

WEEKDAYS = ("понеділок", "вівторок", "середа", "четвер", "п'ятниця", "субота", "неділя")
MONTHS = ("січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня",
          "жовтня", "листопада", "грудня")

_LEAD = r"(?:(?:рейвен|raven)[\s,.!:]+)?(?:а\s+)?(?:(?:скажи|підкажи)(?:\s+мені)?(?:[\s,]+будь\s+ласка)?[\s,]+)?"
_NOW = r"(?:\s+(?:зараз|сьогодні))?"
_TIME = re.compile(_LEAD + rf"(?:котра{_NOW}\s+година|яка\s+зараз\s+година|скільки{_NOW}\s+(?:годин|часу)|"
                   rf"який{_NOW}\s+час|(?:точний\s+)?час){_NOW}")
_DATE = re.compile(_LEAD + rf"(?:яка{_NOW}\s+дата|яке{_NOW}\s+число|який\s+(?:зараз|сьогодні)\s+день|"
                   rf"який{_NOW}\s+день\s+тижня|дату){_NOW}(?:\s+тижня)?")


def clock_context(now=None):
    now = now or datetime.now()
    return f"{WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]} {now.year} року, {now:%H:%M}"


def clock_reply(text, now=None):
    """Відповідь на пряме питання про поточний час чи дату; None — інша репліка."""
    value = " ".join(text.lower().replace("’", "'").split()).strip(" «»\"?.!,")
    now = now or datetime.now()
    if value in {"час", "дату"}:
        return None  # саме слово — не питання
    if _TIME.fullmatch(value):
        return SkillResult(True, f"Зараз {now:%H:%M}.", {"command_type": "time"})
    if _DATE.fullmatch(value):
        return SkillResult(True, f"Сьогодні {WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]}.",
                           {"command_type": "date"})
    return None
