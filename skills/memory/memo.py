"""Файл пам'яті (data/knowledge/info.txt): запис під диктовку, читання й забування з підтвердженням.

Текст записується дослівно, без моделі. Секрети відхиляються. Пошкоджене мовлення сюди не доходить.
"""
import asyncio
import os
import re

from core.confirmation import ConfirmationPrompt
from core.models import SkillResult
from services.storage.knowledge_import import plan_import
from services.storage.knowledge_store import contains_secret, knowledge_terms

MEMORY_FILE = "info.txt"
MAX_MEMO = 1000
_WAKE = re.compile(r"^(?:рейвен|raven)[\s,.!]+", re.I)
_NAME = r"(?:файл\w*\s+)?(?:info|інфо)(?:[\s.,]*(?:txt|тхт))?|файл\w*\s+(?:(?:твоєї\s+|моєї\s+)?пам'яті|(?:бази\s+)?знань)"
_TARGET = rf"(?:{_NAME}|(?:мою\s+|свою\s+|твою\s+)?пам'ять|баз[уи]\s+знань)"
_VERB = r"(?:запиши(?:ть)?|запишіть|допиши|додай|збережи|занеси|внеси|запам'ятай)"
# «запишив файл знань» — типове злиття «запиши в» у розпізнаванні (живий тест 22.12.2026).
_LEAD = re.compile(rf"^{_VERB}(?:в\s+|\s+(?:(?:мені|інформацію|дані|факт|це)\s+)?(?:(?:у|в|до)\s+)?){_TARGET}(?!\w)(.*)$", re.I | re.S)
_TRAIL = re.compile(rf"^{_VERB}[\s,:]+(.+?)[\s,]+(?:у|в|до)\s+{_TARGET}$", re.I | re.S)
_FILLER = re.compile(r"^[\s,.:;-]*(?:(?:таку\s+|цю\s+)?інформацію[\s,:]+)?(?:про\s+мене[\s,:]+)?(?:про\s+те[\s,]+)?"
                     r"(?:що\s+)?", re.I)
_READ_TARGET = re.compile(rf"(?<!\w)(?:{_NAME})(?!\w)", re.I)
_POINTER = re.compile(r"(?:це|цей факт|оце|ось це|то|те)", re.I)  # «запам'ятай це»: дослівно писати нема чого
_WRITE_START = re.compile(rf"^{_VERB}", re.I)


def _normal(text):
    text = _WAKE.sub("", re.sub(r"[’ʼ`]", "'", text.strip()))
    return re.sub(r"^запамятай\b", "запам'ятай", text, flags=re.I).replace("пам'яти", "пам'яті")


def is_write_request(text):
    return bool(_WRITE_START.match(_normal(text)))


def names_memory_file(text):
    """«файл пам'яті», «файл знань», «info.txt» у проханні прочитати."""
    return bool(_READ_TARGET.search(_normal(text)))


def memo_content(content):
    return _FILLER.sub("", content, count=1).strip().rstrip(".!")


def parse_memo(text):
    """Текст для запису; '' — місце назване, а сам запис ще ні; None — інша репліка."""
    value = _normal(text).rstrip(".!? ")
    match = _LEAD.match(value) or _TRAIL.match(value)
    return memo_content(match[1]) if match else None


def reference_operation(request):
    """Довідки теж живуть у файлі пам'яті; перелік, очищення й оновлення бази — окремі команди."""
    operation, title, body = request
    if operation == "add":
        return "add", body if body.startswith(title) else f"{title}: {body}"
    return ("forget_reference", title) if operation == "forget" else None


def memory_operation(request):
    from skills.memory.personal import forget_query
    operation, content = request
    if operation in ("remember", "update"):  # оновлення дописує рядок: чинним є останній
        return "add", memo_content(content)
    if operation == "forget":
        return "forget", forget_query(content)
    return ("clear", "") if operation == "clear" else None


def _path(store):
    return store.import_folder / MEMORY_FILE


def _read(store):
    path = _path(store)
    return path.read_text(encoding="utf-8-sig") if path.exists() else ""


def _write(store, text):
    path = _path(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + ".tmp")  # приховані файли імпорт не читає
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


async def _reindex(store):
    """Одразу оновлює базу; прибирає лише записи самого файлу пам'яті."""
    plan = await asyncio.to_thread(plan_import, store.import_folder, store.imported_files())
    plan.removed &= {MEMORY_FILE}
    if plan.has_changes:
        store.apply_import(plan)


def _reply(text, kind):
    return SkillResult(True, text, {"command_type": kind})


def _unavailable(store):
    """Причина не чіпати файл: він був у базі, але зник із теки (наприклад, iCloud) — не затираємо пам'ять."""
    if not _path(store).exists() and MEMORY_FILE in store.imported_files():
        return _reply("Файл пам'яті зник із теки, тому нічого не змінюю. Перевірте data/knowledge.", "memo_rejected")
    return None


async def _confirmed(context, description):
    return await context.confirm(ConfirmationPrompt(description, description, short_question=True))


async def add_memo(store, content, context):
    content = " ".join(content.split())
    if _POINTER.fullmatch(content):
        return _reply("Скажіть сам факт: «Запам'ятай, що …».", "memo_rejected")
    if contains_secret(content):
        return _reply("Секрети не зберігаю у файлі пам'яті.", "memo_rejected")
    if len(content) > MAX_MEMO:
        return _reply("Запис задовгий. Продиктуйте коротше.", "memo_rejected")
    try:
        blocked = _unavailable(store)
        known = {line.strip().rstrip(".").casefold() for line in _read(store).splitlines()}
        if blocked is not None:
            return blocked
        if content.casefold() in known:
            return _reply("Це вже є у файлі пам'яті.", "memo_add")
        if not await _confirmed(context, f"Записати у файл пам'яті: «{content}»"):
            return _reply("Нічого не записав.", "memo_cancelled")
        current = _read(store)  # файл могли змінити, поки чекали на відповідь
        _write(store, current + ("" if not current or current.endswith("\n") else "\n") + content + ".\n")
    except UnicodeDecodeError:
        return _reply("Файл пам'яті має невідоме кодування, тому нічого не змінюю.", "memo_rejected")
    await _reindex(store)
    return _reply("Записав у файл пам'яті.", "memo_add")


def _matches(line, topic):
    stems, words = knowledge_terms(topic), knowledge_terms(line)
    return bool(stems) and (topic.casefold() in line.casefold()
                            or all(any(_same_word(stem, word) for word in words) for stem in stems))


def _same_word(first, second):
    """Відмінкові форми: «Тараса» — «Тарас», «каву» — «кава». Рядок усе одно показуємо перед видаленням."""
    common = len(os.path.commonprefix((first, second)))
    return common >= max(3, len(first) - 2, len(second) - 2)


async def forget_memo(store, topic, context, reset_dialog):
    """Прибирає рядки файлу пам'яті за темою; None, якщо таких рядків немає.

    Розмова починається наново: інакше модель назве забутий факт з історії діалогу.
    """
    try:
        lines = [line.strip() for line in _read(store).splitlines() if _matches(line, topic)]
        if not lines:
            return None
        if not await _confirmed(context, "Прибрати з файлу пам'яті й почати нову розмову: " + "; ".join(lines)):
            return _reply("Файл пам'яті не змінено.", "memo_cancelled")
        kept = [line for line in _read(store).splitlines() if line.strip() not in lines]
        reset_dialog()  # спершу контекст: збій тут не залишить хибного «забув»
        _write(store, "".join(line + "\n" for line in kept))
    except UnicodeDecodeError:
        return None
    await _reindex(store)
    return _reply("Прибрав із файлу пам'яті. Починаємо нову розмову.", "memo_forget")


async def clear_memo(store, facts, context, reset_dialog):
    """«Забудь усе»: порожній файл пам'яті, старі факти й нова розмова; інші файли теки лишаються."""
    blocked = _unavailable(store)
    if blocked is not None:
        return blocked
    if not await _confirmed(context, "Забути все з файлу пам'яті й почати нову розмову"):
        return _reply("Файл пам'яті не змінено.", "memo_cancelled")
    reset_dialog()
    facts.clear()
    _write(store, "")
    await _reindex(store)
    return _reply("Файл пам'яті очищено. Починаємо нову розмову.", "memo_clear")


def memo_text(store):
    """Вміст файлу пам'яті одним рядком для переліку «що ти пам'ятаєш»."""
    if store is None or getattr(store, "import_folder", None) is None:
        return ""
    try:
        return " ".join(_read(store).split())
    except (OSError, UnicodeDecodeError):
        return ""
