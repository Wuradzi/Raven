"""Готує текст до озвучення: цифри, одиниці, латиниця й розмітка стають українськими словами."""

from __future__ import annotations

import re
import unicodedata

ONES = ("нуль", "один", "два", "три", "чотири", "п'ять", "шість", "сім", "вісім", "дев'ять", "десять", "одинадцять",
        "дванадцять", "тринадцять", "чотирнадцять", "п'ятнадцять", "шістнадцять", "сімнадцять", "вісімнадцять",
        "дев'ятнадцять")
TENS = ("", "", "двадцять", "тридцять", "сорок", "п'ятдесят", "шістдесят", "сімдесят", "вісімдесят", "дев'яносто")
HUNDREDS = ("", "сто", "двісті", "триста", "чотириста", "п'ятсот", "шістсот", "сімсот", "вісімсот", "дев'ятсот")
SCALES = ((10**9, ("мільярд", "мільярди", "мільярдів"), False), (10**6, ("мільйон", "мільйони", "мільйонів"), False),
          (1000, ("тисяча", "тисячі", "тисяч"), True))
# Порядкові основи; закінчення додається за родом і відмінком.
ORDINAL = {1: "перш", 2: "друг", 3: "трет", 4: "четверт", 5: "п'ят", 6: "шост", 7: "сьом", 8: "восьм", 9: "дев'ят",
           10: "десят", 11: "одинадцят", 12: "дванадцят", 13: "тринадцят", 14: "чотирнадцят", 15: "п'ятнадцят",
           16: "шістнадцят", 17: "сімнадцят", 18: "вісімнадцят", 19: "дев'ятнадцят", 20: "двадцят", 30: "тридцят",
           40: "сороков", 50: "п'ятдесят", 60: "шістдесят", 70: "сімдесят", 80: "вісімдесят", 90: "дев'яност"}
MONTH = (r"(?:січня|лютого|березня|квітня|травня|червня|липня|серпня|вересня|жовтня|листопада|грудня)")
FEMININE = r"(?:хвилин|годин|секунд|гривн|тисяч|частин|сторін|сторінк|копійк|новин|програм|дитин|особ|країн|річ|ноч)"
UNITS = (("°C", ("градус", "градуси", "градусів"), False), ("°", ("градус", "градуси", "градусів"), False),
         ("%", ("відсоток", "відсотки", "відсотків"), False), ("км/год", ("кілометр на годину", "кілометри на годину",
                                                                         "кілометрів на годину"), False),
         ("м/с", ("метр на секунду", "метри на секунду", "метрів на секунду"), False),
         ("ГБ", ("гігабайт", "гігабайти", "гігабайтів"), False), ("МБ", ("мегабайт", "мегабайти", "мегабайтів"), False),
         ("грн", ("гривня", "гривні", "гривень"), True), ("₴", ("гривня", "гривні", "гривень"), True),
         ("$", ("долар", "долари", "доларів"), False), ("€", ("євро", "євро", "євро"), False),
         ("км", ("кілометр", "кілометри", "кілометрів"), False), ("кг", ("кілограм", "кілограми", "кілограмів"), False),
         ("мм", ("міліметр", "міліметри", "міліметрів"), False), ("см", ("сантиметр", "сантиметри", "сантиметрів"), False),
         ("год", ("година", "години", "годин"), True), ("хв", ("хвилина", "хвилини", "хвилин"), True),
         ("м", ("метр", "метри", "метрів"), False), ("с", ("секунда", "секунди", "секунд"), True))
WORDS = {"raven": "рейвен", "google": "гугл", "youtube": "ютуб", "chrome": "хром", "safari": "сафарі",
         "telegram": "телеграм", "windows": "віндовс", "linux": "лінукс", "macos": "мак оу ес", "gemini": "джеміні",
         "groq": "ґрок", "whisper": "віспер", "wifi": "вайфай", "wi-fi": "вайфай", "calculator": "калькулятор",
         "spotify": "спотіфай", "apple": "епл", "iphone": "айфон", "microsoft": "майкрософт", "word": "ворд",
         "excel": "ексель", "finder": "файндер", "firefox": "файрфокс", "python": "пайтон", "discord": "діскорд",
         "steam": "стім", "notes": "ноутс", "music": "м'юзік", "open": "оупен", "facebook": "фейсбук",
         "instagram": "інстаграм", "viber": "вайбер", "whatsapp": "вотсап", "zoom": "зум", "online": "онлайн",
         "claude": "клод", "flash": "флеш", "lite": "лайт", "usb": "ю ес бі", "pdf": "пі ді еф", "docx": "док екс",
         "code": "код", "studio": "студіо", "visual": "віжуал", "terminal": "термінал", "settings": "сеттінгс",
         "system": "систем", "photos": "фотос", "mail": "мейл", "store": "стор", "edge": "едж", "txt": "те екс те"}
PAIRS = (("sch", "ш"), ("sh", "ш"), ("ch", "ч"), ("th", "т"), ("ph", "ф"), ("ck", "к"), ("oo", "у"), ("ee", "і"),
         ("qu", "кв"), ("ya", "я"), ("yu", "ю"), ("ye", "є"))
LETTERS = dict(zip("abcdefghijklmnopqrstuvwxyz",
                   ("а", "б", "к", "д", "е", "ф", "г", "г", "і", "дж", "к", "л", "м", "н", "о", "п", "к", "р", "с", "т",
                    "у", "в", "в", "кс", "і", "з"), strict=True))
SPELLED = dict(zip("abcdefghijklmnopqrstuvwxyz",
                   ("ей", "бі", "сі", "ді", "і", "еф", "джі", "ейч", "ай", "джей", "кей", "ел", "ем", "ен", "оу", "пі",
                    "к'ю", "ар", "ес", "ті", "ю", "ві", "дабл ю", "екс", "вай", "зет"), strict=True))


def plural(number: int, forms: tuple[str, str, str]) -> str:
    if number % 100 in range(11, 15):
        return forms[2]
    return forms[0] if number % 10 == 1 else forms[1] if number % 10 in (2, 3, 4) else forms[2]


def cardinal(number: int, feminine: bool = False) -> str:
    if number < 0:
        return "мінус " + cardinal(-number, feminine)
    if number == 0:
        return ONES[0]
    if number >= 10**12:
        return " ".join(ONES[int(digit)] for digit in str(number))
    words: list[str] = []
    for size, forms, scale_feminine in SCALES:
        count, number = divmod(number, size)
        if count:
            words += ([] if count == 1 else [cardinal(count, scale_feminine)]) + [plural(count, forms)]
    words.append(HUNDREDS[number // 100])
    number %= 100
    if number >= 20:
        words.append(TENS[number // 10])
        number %= 10
    if number:
        words.append({1: "одна", 2: "дві"}.get(number, ONES[number]) if feminine else ONES[number])
    return " ".join(word for word in words if word)


def ordinal(number: int, ending: str) -> str:
    """ending: «а» — перша, «е» — перше, «ого» — першого, «ій» — першій."""
    if number == 0:
        return "нульов" + ending
    if number % 100 == 0:
        return cardinal(number)
    head, tail = divmod(number, 100)
    prefix = [cardinal(head * 100)] if head else []
    if tail > 20 and tail % 10:
        prefix.append(TENS[tail // 10])
        tail %= 10
    if tail == 3:
        ending = {"а": "я", "е": "є", "ого": "ього", "ій": "ій", "ому": "ьому", "ий": "ій"}[ending]
    return " ".join([*prefix, ORDINAL[tail] + ending])


def _clock(match: re.Match) -> str:
    hour, minute = int(match["hour"]), int(match["minute"])
    if hour > 23 or minute > 59:
        return match[0]
    before = (match["before"] or "").strip().lower()
    locative = before in ("о", "об")
    word = ordinal(hour, "ій" if locative else "а") + (" годині" if locative else " година")
    if minute:
        word += f" {cardinal(minute, True)} {plural(minute, ('хвилина', 'хвилини', 'хвилин'))}"
    return (match["before"] or "") + word


def _date(match: re.Match) -> str:
    day = int(match["day"])
    if not 1 <= day <= 31:
        return match[0]
    neuter = re.search(r"(?:сьогодні|завтра|понеділок|вівторок|середа|четвер|п'ятниця|субота|неділя)[,\s]*$",
                       match.string[:match.start()], re.IGNORECASE)
    value = f"{ordinal(day, 'е' if neuter else 'ого')} {match['month']}"
    if match["year"]:
        value += f" {ordinal(int(match['year']), 'ого')} року"
    return value


def _unit(match: re.Match) -> str:
    forms, feminine = next((forms, feminine) for unit, forms, feminine in UNITS if unit == match["unit"])
    whole, fraction = match["whole"], match["fraction"]
    sign = "мінус " if match["sign"] else ""
    if fraction:
        head, *rest = forms[1].split(" ")  # після дробу — родовий: «три кома п'ять кілометра»
        if not feminine and head.endswith("и"):
            head = head[:-1] + "а"
        return " ".join([sign + _decimal(whole, fraction), head, *rest])
    number = int(whole)
    return f"{sign}{cardinal(number, feminine)} {plural(number, forms)}"


def _decimal(whole: str, fraction: str) -> str:
    digits = cardinal(int(fraction)) if len(fraction) <= 2 and fraction[0] != "0" else \
        " ".join(ONES[int(digit)] for digit in fraction[:4])
    return f"{cardinal(int(whole))} кома {digits}"


def _number(match: re.Match) -> str:
    whole, fraction = match["whole"], match["fraction"]
    sign = "мінус " if match["sign"] else ""
    if fraction:
        return sign + _decimal(whole, fraction)
    if len(whole) > 1 and whole[0] == "0":  # коди й телефони читаємо цифрами
        return sign + " ".join(ONES[int(digit)] for digit in whole)
    feminine = re.match(r"\s+" + FEMININE, match.string[match.end():], re.IGNORECASE) is not None
    return sign + cardinal(int(whole), feminine)


def _latin(match: re.Match) -> str:
    word = match[0]
    lower = word.lower()
    if lower in WORDS:
        return WORDS[lower]
    if len(word) <= 4 and word.isupper():
        return " ".join(SPELLED[letter] for letter in lower)
    for source, target in PAIRS:
        lower = lower.replace(source, target)
    return "".join(LETTERS.get(letter, letter) for letter in lower)


def for_speech(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("’", "'").replace("ʼ", "'").replace("`", "'")
    text = re.sub(r"'''.*?(?:'''|$)", " Код показав на екрані. ", text, flags=re.DOTALL)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://(?:www\.)?([^\s/]+)\S*", r"\1", text)
    text = re.sub(r"\s*\[\d+(?:,\s*\d+)*\]", "", text)
    text = re.sub(r"^\s*(?:[-*•]|#{1,6})\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"[*_#|<>~\\]+", " ", text)
    text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}\b)", "", text)
    text = text.replace("−", "-")
    text = re.sub(rf"\b(?P<day>\d{{1,2}}) (?P<month>{MONTH})(?: (?P<year>\d{{4}})(?: року| р\.)?)?", _date, text)
    text = re.sub(r"(?P<before>\b[оО]б? )?\b(?P<hour>\d{1,2}):(?P<minute>\d{2})\b(?!:\d)", _clock, text)
    text = re.sub(r"\b([12]\d{3}) (року|році|рік)\b", lambda match: ordinal(int(match[1]), {
        "року": "ого", "році": "ому", "рік": "ий"}[match[2]]) + " " + match[2], text)
    units = "|".join(re.escape(unit) for unit, _, _ in UNITS)
    number = r"(?P<sign>(?<![\w\d])[-])?\b(?P<whole>\d+)(?:[.,](?P<fraction>\d+))?"
    text = re.sub(r"(?<=\d)\s*[–—-]\s*(?=\d)", " - ", text)
    text = re.sub(rf"{number}\s?(?P<unit>{units})(?![\w/])", _unit, text)
    text = re.sub(number, _number, text)
    text = text.replace("№", "номер ").replace("&", " і ").replace("+", " плюс ").replace("=", " дорівнює ")
    text = re.sub(r"[A-Za-z]+(?:-[A-Za-z]+)*", _latin, text)
    text = re.sub(r"[«»“”„\"()\[\]{}]", "", text)
    text = re.sub(r"[^\w\s!',\-.:;?—]", " ", text)
    text = re.sub(r"\s+([,.!?;:])", r"\1", re.sub(r"\s+", " ", text)).strip()
    return text if re.search(r"\w", text) else ""
