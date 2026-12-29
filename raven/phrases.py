"""Локальне розуміння коротких фраз: звертання, згода, зупинка. Працює без мережі й моделі."""

from __future__ import annotations

import re

from raven.tools.planner import MONTHS, WEEKDAYS

# Як різні розпізнавачі записують ім'я «Рейвен».
WAKE = ("рейвен", "рейван", "рейвін", "рейвене", "рівен", "ревен", "райвен", "рейвон", "raven", "reiven", "reyven",
        "рейбен", "рейвем")
YES = {"так", "ага", "угу", "давай", "добре", "гаразд", "авжеж", "звісно", "звичайно", "підтверджую", "дозволяю", "згоден",
       "згодна", "можна", "окей", "ок", "okay", "ok", "yes", "роби", "виконуй", "точно", "валяй", "певно", "дозволю",
       "дозволію", "tak"}
NO = {"ні", "не", "нє", "нет", "скасуй", "скасувати", "відміна", "відміни", "стоп", "стій", "передумав", "передумала",
      "забудь", "no", "ані"}
DO = {"запусти", "запустити", "стартуй", "зроби", "виконай", "роби", "робити", "закрий", "закривай",
      "видали", "видаляй", "збільш", "запускай", "його", "її"}
POLITE = {"будь", "ласка", "дякую", "рейвен", "вже", "це", "і", "та"}
STOP = {"стоп", "стій", "зупинись", "замовкни", "тихо", "досить", "помовч", "stop", "мовчи", "годі"}
NEW = re.compile(r"(?:розпочни|почни|розпочати|почати|розпочнемо|почнемо|розпочне|створи|відкрий|давай|хочу|можеш|"
                 r"команда)?\s*(?:розпочати|почати|розпочнемо|почнемо)?\s*нов(?:у|а|ої|ий)\s+(?:розмов\w|чат|діалог)|"
                 r"(?:почни|почнемо|розпочни)\s+(?:спочатку|з\s+чистого\s+аркуша)")
TIME = re.compile(r"(?:а\s+)?(?:(?:скажи|підкажи)\s+)?(?:мені\s+)?(?:котра(?:\s+(?:зараз|вже))?\s+година|"
                  r"яка\s+зараз\s+година|скільки(?:\s+зараз)?\s+(?:часу|годин)|(?:який\s+зараз|точний)\s+час)"
                  r"(?:\s+зараз)?")
DATE = re.compile(r"(?:а\s+)?(?:(?:скажи|підкажи)\s+)?(?:мені\s+)?(?:яке\s+сьогодні\s+число|"
                  r"який\s+сьогодні\s+день(?:\s+тижня)?|яка\s+сьогодні\s+дата|який\s+день\s+сьогодні)")
# Типові вигадки розпізнавачів на тиші й шумі.
HALLUCINATION = re.compile(r"(?:дякую за (?:перегляд|увагу)|продовження (?:слідує|далі)|субтитр\w*.*|"
                           r"підписуйтес\w*.*|до зустрічі в наступн\w+ відео|редактор субтитрів.*|thank you.*|thanks for.*)")


def tokens(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower().replace("’", "'").replace("ʼ", "'"))


def plain(text: str) -> str:
    return " ".join(tokens(text))


def _sounds_like_wake(token: str) -> bool:
    folded = token.replace("э", "е").replace("ы", "и")
    return folded in WAKE or folded.rstrip("у") in WAKE and len(folded) > 6


def strip_wake(text: str) -> tuple[bool, str]:
    """(чи звернулися до Raven, решта фрази). Ім'я шукаємо лише серед перших трьох слів або останнім."""
    text = re.sub(r"\bрей[\s,.-]+[іие]?вен\b", "Рейвен", text, flags=re.IGNORECASE)  # ім'я, розірване навпіл
    found = [(match.group(), match.start(), match.end()) for match in re.finditer(r"[\w'’ʼ]+", text)]
    for index, (word, start, end) in enumerate(found):
        if not _sounds_like_wake(word.lower()):
            continue
        if index < 3:
            before = plain(text[:start])
            lead = "" if before in {"", "гей", "ей", "ок", "окей", "привіт", "слухай", "а", "hey", "ok"} \
                else text[:start]
            return True, (lead + " " + text[end:]).strip(" ,.!?:;—-") + (text[-1] if text[-1] in "?!" and
                                                                         index < len(found) - 1 else "")
        if index == len(found) - 1:
            return True, text[:start].strip(" ,.!?:;—-")
    return False, text


def interruption(heard: str, own: str) -> tuple[bool, str]:
    """(чи перебили Raven, прохання після імені). `own` — те, що він зараз вимовляє сам і чує з динаміків."""
    mine = set(tokens(own))
    found = [match for match in re.finditer(r"[\w'’ʼ]+", heard) if match.group().lower() not in mine]
    for match in reversed(found):
        if _sounds_like_wake(match.group().lower()) and not any(map(_sounds_like_wake, mine)):
            return True, heard[match.end():].strip(" ,.!?:;—-")
    return any(match.group().lower() in STOP for match in found), ""


def consent(text: str, question: str = "") -> bool | None:
    """True — згода, False — відмова, None — щось інше. Сумнівне ніколи не стає згодою.

    Після «так» дозволено лише слова із самого запитання: «Так, закрий» — згода, а «Добре, яка погода» — ні.
    """
    words = [word for word in tokens(text) if word not in POLITE]
    if not words or len(words) > 5:
        return None
    asked = {word[:4] for word in tokens(question) if len(word) >= 4}
    if words[0] in NO:
        return None if words[0][:4] in asked else False  # «скасуй» на «Скасувати?» двозначне
    if words[0] not in YES:
        return None
    if all(word in YES or word in DO or word[:4] in asked for word in words[1:]):
        return True
    return None


def agreed(local: str, cloud: str, question: str = "") -> bool | None:
    """Згода за двома розпізнаваннями. «Так» і «ні» короткі, тому розбіжність — привід перепитати."""
    first, second = consent(local, question), consent(cloud, question)
    if first is None:
        # Локальна модель почула щось схоже на «ні» («мі», «не»), а хмара — «так»: не віримо жодній.
        if second and plain(local)[:1] in ("н", "м", "n", "m"):
            return None
        return second
    if first and not second:
        return None  # хмара почула інше або більше слів: «Так, але спочатку…»
    return None if second and not first else first


def is_stop(text: str) -> bool:
    words = [word for word in tokens(text) if word not in POLITE and not _sounds_like_wake(word)]
    return 0 < len(words) <= 2 and all(word in STOP for word in words)


def is_new_conversation(text: str) -> bool:
    value = " ".join(word for word in tokens(text) if word not in {"будь", "ласка"})
    return bool(NEW.fullmatch(value))


def clock_answer(text: str, now) -> str | None:
    value = plain(text)
    if TIME.fullmatch(value):
        return f"Зараз {now:%H:%M}."
    if DATE.fullmatch(value):
        return f"Сьогодні {WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]}."
    return None


def looks_like_speech(text: str) -> bool:
    """Чи схоже розпізнане на справжню українську репліку, а не на шум або помилку мови."""
    value = plain(text)
    if not value or HALLUCINATION.fullmatch(value):
        return False
    cyrillic = len(re.findall(r"[а-яіїєґё]", value))
    latin = len(re.findall(r"[a-zà-žąćęłńóśźż]", value))
    # «Відкрий Google Chrome»: латинська назва довша за саме прохання, але це звичайна команда.
    return cyrillic >= 3 or cyrillic >= latin or value in YES


CLOSING = re.compile(
    r"(?:будь ласка\s*)?(?:звертайся|звертайтеся|звертайтесь)\b.*|"
    r"(?:якщо|коли)\b.*\b(?:дай(?:те)? знати|звертай\w*|кажи|скажи|пиши|питай|запитуй)|"
    r"(?:просто )?дай(?:те)? знати(?: якщо\b.*)?|"
    r"(?:чим|як) (?:ще )?(?:я )?(?:можу |можна )?(?:ще )?(?:тобі |вам )?допомогти(?: ще)?|"
    r"(?:я |чи )?можу (?:тобі )?(?:ще )?допомогти (?:ще )?(?:з )?(?:чимось|чим|щось)\b.*|"
    r"(?:я )?(?:завжди |радий |готовий )+(?:тобі |вам )?допомогти.*|"
    r"(?:що|чи|може)?\s*(?:тебе |тобі )?ще (?:щось )?(?:тебе |тобі )?(?:цікавить|цікаво|потрібно|треба)")


def is_closing(sentence: str) -> bool:
    """Шаблонна пропозиція допомоги: «Звертайся, якщо ще щось знадобиться», «…дай знати»."""
    return bool(CLOSING.fullmatch(plain(sentence)))
