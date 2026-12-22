"""Explicit knowledge-base phrases: add, list, forget, clear, update. Changes need confirmation."""
import asyncio
import re
from difflib import SequenceMatcher

from core.confirmation import ConfirmationPrompt
from core.models import SkillResult
from services.storage.knowledge_store import MAX_TEXT, MAX_TITLE, KnowledgeError, contains_secret

_ADD = re.compile(r"(?:додай (?:у|в|до) баз[иу] знань|запам'ятай як довідку)[,:\s]+(.+)", re.I | re.S)
# «База даних» is accepted only for the read-only list; changes need the exact «базу знань».
# «данних» is a common STT spelling (live test 06.11.2026: it became a web search).
_LIST = re.compile(r"(?:що (?:є )?(?:у|в) (?:твоїй )?базі (?:знань|дан+их)|покажи базу (?:знань|дан+их))", re.I)
_FORGET = re.compile(r"(?:забудь(?:те)?|видал(?:и|іть)) довідку(?: про)?\s+(.+)", re.I)
_CLEAR = re.compile(r"(?:очист(?:и|іть)|видал(?:и|іть)) базу знань", re.I)
_UPDATE = re.compile(r"(?:онов(?:и|іть)|оновити|імпортуй файли (?:у|в|до)) баз[уи] знань(?: з файлів)?", re.I)
# STT-damaged whole commands without arguments (live tests 04.11.2026: «О нову базу знань»,
# «Що я в базі знань?»). Only the read-only list and the update plan, which is confirmed.
_LIST_LOOSE = re.compile(r"що\s+(?:\S+\s+){0,2}(?:у|в)\s+(?:твоїй\s+)?базі\s+(?:знань|дан+их)", re.I)
_UPDATE_TAIL = re.compile(r"(.{1,12}?)\s*баз[уи] знань", re.I)
IMPORT_FOLDER_LABEL = "data/knowledge"
_SKIP_REASONS = {
    "secret": "секрети", "unsupported": "непідтримуваний формат", "too_large": "більше 2 МіБ",
    "unreadable": "не прочитано", "empty": "без тексту", "outside_folder": "посилання за межі теки",
    "limit": "ліміт бази",
}


# Єдина точка входу «запам'ятай…»: факт про користувача — в особисту пам'ять, довідка — в базу знань.
_ABOUT_ME = re.compile(r"(?<![\w'])(?:я|мене|мені|мною|мій|моя|моє|мої|мого|моєї|моїх|моїм|моєму|моїми|мою|"
                       r"наш|наша|наше|наші|нашого|нашої|нас|нам)(?![\w'])", re.I)
_PERSONAL_LEAD = re.compile(r"^про\s+мене\b", re.I)
REFERENCE_MIN_WORDS = 5


def remember_destination(content):
    """'personal' або 'knowledge' для «запам'ятай …», без моделі й лише за текстом.

    Про себе («я», «мій», «про мене …») і короткі пари «тема: значення» — особиста пам'ять;
    довше речення без першої особи — довідка в базі знань.
    """
    value = re.sub(r"[’ʼ]", "'", content.strip())
    if _PERSONAL_LEAD.match(value) or _ABOUT_ME.search(value):
        return "personal"
    words = re.findall(r"[\w'-]+", re.sub(r"^що\s+", "", value, flags=re.I))
    return "knowledge" if len(words) >= REFERENCE_MIN_WORDS else "personal"


def reference_request(content):
    """(«add», тема, текст) для довідки, сказаної через «запам'ятай …»."""
    value = re.sub(r"^що\s+", "", content.strip().rstrip(".!?"), flags=re.I)
    title, sep, body = value.partition(":")
    return ("add", title.strip(), body.strip()) if sep and body.strip() else ("add", value[:60], value)


def _collapse_repeats(value):
    """The same sentence said twice in one utterance counts once."""
    sentences = [part.strip().rstrip(".!?") for part in re.split(r"(?<=[.!?])\s+", value) if part.strip()]
    if len(sentences) > 1 and len({sentence.casefold() for sentence in sentences}) == 1:
        return sentences[0]
    return value


def parse_knowledge_request(text):
    """(operation, title, body) or None; never matches personal-memory phrases."""
    value = _collapse_repeats(re.sub(r"[’ʼ]", "'", text.strip())).rstrip(".!?")
    value = re.sub(r"^запамятай\b", "запам'ятай", value, flags=re.I)
    match = _ADD.fullmatch(value)
    if match:
        content = match[1].strip()
        title, sep, body = content.partition(":")
        return ("add", title.strip(), body.strip()) if sep and body.strip() else ("add", content[:60], content)
    for operation, pattern in (("list", _LIST), ("clear", _CLEAR), ("update", _UPDATE)):
        if pattern.fullmatch(value):
            return (operation, "", "")
    match = _FORGET.fullmatch(value)
    return ("forget", match[1].strip(), "") if match else _fuzzy_request(value)


def _fuzzy_request(value):
    """A misheard list or update command; the update still shows its plan for confirmation."""
    if _LIST_LOOSE.fullmatch(value):
        return ("list", "", "")
    match = _UPDATE_TAIL.fullmatch(value)
    if match and SequenceMatcher(None, match[1].replace(" ", "").casefold(), "онови").ratio() >= 0.6:
        return ("update", "", "")
    return None


_FILE_READ = re.compile(r"\b(?:прочитай(?:те)?|покажи|переглянь|що)\b", re.I)
_FILE_WORD = re.compile(r"файл|документ", re.I)
SPOKEN_FILE_LIMIT = 600


def imported_file_request(text, names, *, bare=False):
    """Назва імпортованого файлу, вміст якого просять прочитати, або None.

    Потрібні слово читання й повна назва з розширенням («прочитай info.txt», «що всередині файлу info.txt»)
    або назва без розширення разом зі словом «файл». `bare` — відповідь на «Який файл прочитати?».
    """
    from skills.memory.memo import MEMORY_FILE, is_write_request, names_memory_file
    if len(text) > 150 or is_write_request(text) or not (bare or _FILE_READ.search(text)):
        return None
    if MEMORY_FILE in names and _FILE_WORD.search(text) and names_memory_file(text):
        return MEMORY_FILE
    for name in sorted(names, key=len, reverse=True):
        stem, dot, extension = name.rpartition(".")
        full = re.escape(stem) + r"[\s.,]*" + re.escape(extension) if dot else re.escape(name)
        pattern = full if not (bare or _FILE_WORD.search(text)) else f"(?:{full}|{re.escape(stem or name)})"
        if re.search(rf"(?<!\w){pattern}(?!\w)", text, re.I):
            return name
    return None


def imported_file_reply(store, name):
    """Вміст файлу з бази знань: локально, лише читання, без моделі й без згоди на хмару."""
    chunks = [entry["text"] for entry in store.entries()
              if entry.get("source", {}).get("kind") == "file" and entry["source"].get("name") == name]
    content = " ".join(" ".join(chunks).split())
    if len(content) > SPOKEN_FILE_LIMIT:
        content = content[:SPOKEN_FILE_LIMIT].rsplit(" ", 1)[0] + "… Це початок файлу."
    return SkillResult(True, f"У файлі {name}: {content}", {"command_type": "knowledge_file"})


async def _confirmed(context, description):
    return await context.confirm(ConfirmationPrompt(description, description, short_question=True))


def _cancelled():
    return SkillResult(True, "Зміни бази знань скасовано.", {"command_type": "knowledge_cancelled"})


async def handle_knowledge_request(request, context):
    operation, title, body = request
    store = context.services["knowledge"]
    if operation == "list":
        return _list(store)
    if operation == "add":
        return await _add(store, title, body, context)
    if operation == "forget":
        return await _forget(store, title, context)
    if operation == "update":
        return await _update(store, context)
    if not await _confirmed(context, "Очистити всю базу знань"):
        return _cancelled()
    had_files = bool(store.imported_files())
    store.clear()
    note = " Файли в теці лишилися: після перезапуску або зміни Raven прочитає їх знову." if had_files else ""
    return SkillResult(True, "Базу знань очищено." + note, {"command_type": "knowledge_clear"})


def reference_labels(store, *, skip=None):
    """Назви довідок без дублів: тема запису або «файл <ім'я>» для імпортованих, крім файлу `skip`."""
    labels = []
    for entry in store.entries():
        source = entry.get("source", {})
        if skip is not None and source.get("name") == skip:
            continue
        label = f"файл {source['name']}" if source.get("kind") == "file" else entry["title"]
        if label not in labels:
            labels.append(label)
    return labels


def _list(store):
    labels = reference_labels(store)
    return SkillResult(True, ("У базі знань: " + "; ".join(labels[:20]) + ".") if labels else
                       "База знань поки порожня.", {"command_type": "knowledge_list"})


async def _add(store, title, body, context):
    if contains_secret(title + " " + body):
        return SkillResult(True, "Секрети не зберігаю в базі знань.", {"command_type": "knowledge_rejected"})
    if len(title) > MAX_TITLE or len(body) > MAX_TEXT:
        return SkillResult(True, f"Довідка задовга: тема до {MAX_TITLE}, текст до {MAX_TEXT} символів.",
                           {"command_type": "knowledge_rejected"})
    if not await _confirmed(context, f"Додати в базу знань довідку «{title}»"):
        return _cancelled()
    try:
        store.add(title, body)
    except KnowledgeError:
        return SkillResult(True, "Не вдалося додати довідку: база знань заповнена або запис порожній.",
                           {"command_type": "knowledge_rejected"})
    return SkillResult(True, f"Додано в базу знань: «{title}».", {"command_type": "knowledge_add"})


async def _forget(store, topic, context):
    entries = store.matching(topic)
    if not entries:
        return SkillResult(True, "Не знайшов довідок із такою темою.", {"command_type": "knowledge_forget"})
    titles = "; ".join(entry["title"] for entry in entries[:10])
    if not await _confirmed(context, f"Видалити з бази знань: {titles}"):
        return _cancelled()
    count = store.remove_ids({entry["id"] for entry in entries})
    from_files = any(entry.get("source", {}).get("kind") == "file" for entry in entries)
    note = " Файл лишився в теці: видаліть його, інакше довідка повернеться після перезапуску." if from_files else ""
    return SkillResult(True, f"Видалено довідок: {count}." + note, {"command_type": "knowledge_forget"})


async def _update(store, context):
    from services.storage.knowledge_import import plan_import
    folder = store.import_folder
    if folder is None:
        return SkillResult(True, "Імпорт файлів недоступний у цій сесії.", {"command_type": "knowledge_update"})
    if not folder.is_dir():
        folder.mkdir(parents=True, exist_ok=True)
        return SkillResult(True, f"Створив теку {IMPORT_FOLDER_LABEL}. Покладіть туди файли й скажіть "
                           "«Онови базу знань».", {"command_type": "knowledge_update"})
    # Reading up to hundreds of documents must not block the voice/asyncio loop.
    plan = await asyncio.to_thread(plan_import, folder, store.imported_files())
    skipped = _skipped_summary(plan.skipped)
    if not plan.has_changes:
        return SkillResult(True, "Змін у теці немає." + skipped, {"command_type": "knowledge_update"})
    description = (f"Оновити базу знань з теки {IMPORT_FOLDER_LABEL}: нових файлів {len(plan.new)}, "
                   f"змінених {len(plan.changed)}, видалених {len(plan.removed)}")
    if not await _confirmed(context, description):
        return _cancelled()
    counts = store.apply_import(plan)
    return SkillResult(True, f"Базу знань оновлено: додано {counts['added']}, оновлено {counts['updated']}, "
                       f"видалено {counts['removed']} файлів." + _skipped_summary(plan.skipped),
                       {"command_type": "knowledge_update", **counts})


def _skipped_summary(skipped):
    if not skipped:
        return ""
    reasons = sorted({_SKIP_REASONS.get(code, code) for code in skipped.values()})
    return f" Пропущено файлів: {len(skipped)} ({', '.join(reasons)})."
