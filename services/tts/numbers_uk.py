# -*- coding: utf-8 -*-
"""Числа словами українською для Piper (він не вимовляє цифр). Відмінок і рід спрощені:
називний, чоловічий рід; «один/одна» тощо не узгоджуються з іменником."""
from __future__ import annotations

import re

_ONES = ['нуль', 'один', 'два', 'три', 'чотири', "п'ять", 'шість', 'сім', 'вісім', "дев'ять", 'десять',
         'одинадцять', 'дванадцять', 'тринадцять', 'чотирнадцять', "п'ятнадцять", 'шістнадцять',
         'сімнадцять', 'вісімнадцять', "дев'ятнадцять"]
_TENS = ['', '', 'двадцять', 'тридцять', 'сорок', "п'ятдесят", 'шістдесят', 'сімдесят', 'вісімдесят', "дев'яносто"]
_HUNDREDS = ['', 'сто', 'двісті', 'триста', 'чотириста', "п'ятсот", 'шістсот', 'сімсот', 'вісімсот', "дев'ятсот"]
_UNITS = [(1_000_000_000, 'мільярд', 'мільярди', 'мільярдів', False),
          (1_000_000, 'мільйон', 'мільйони', 'мільйонів', False),
          (1_000, 'тисяча', 'тисячі', 'тисяч', True)]


def _below_thousand(number: int, feminine: bool = False) -> list[str]:
    words = []
    if number >= 100:
        words.append(_HUNDREDS[number // 100])
        number %= 100
    if number >= 20:
        words.append(_TENS[number // 10])
        number %= 10
        if number:
            words.append(_ONES[number])
    elif number:
        words.append(_ONES[number])
    if feminine and words:
        words[-1] = {'один': 'одна', 'два': 'дві'}.get(words[-1], words[-1])
    return words


def _plural(number: int, one: str, few: str, many: str) -> str:
    if 11 <= number % 100 <= 14:
        return many
    return one if number % 10 == 1 else few if 2 <= number % 10 <= 4 else many


def number_to_words(number: int) -> str:
    if number < 0:
        return 'мінус ' + number_to_words(-number)
    if number == 0:
        return _ONES[0]
    if number >= 1_000_000_000_000:
        return ' '.join(_ONES[int(d)] for d in str(number))  # надвеликі числа — по цифрах
    words = []
    for size, one, few, many, feminine in _UNITS:
        part, number = divmod(number, size)
        if part == 1 and size == 1_000:
            words.append(one)  # «тисяча», а не «одна тисяча»
        elif part:
            words += _below_thousand(part, feminine) + [_plural(part, one, few, many)]
    words += _below_thousand(number)
    return ' '.join(words)


def _digits(fraction: str) -> str:
    return ' '.join(number_to_words(int(d)) for d in fraction) if len(fraction) > 2 else number_to_words(int(fraction))


def speak_numbers(text: str) -> str:
    """Замінює цифри словами: 12:30, -5, 3,5, 20%, 15 °C, №7."""
    text = re.sub(r'(?<=\d)[ \u00a0](?=\d{3}\b)', '', text)  # 1 200 -> 1200
    text = re.sub(r'(\d{1,2}):(\d{2})\b', lambda m: number_to_words(int(m[1])) + ' ' +
                  (number_to_words(int(m[2])) if m[2] != '00' else ''), text)
    text = re.sub(r'№\s*', 'номер ', text)
    text = re.sub(r'(?<![\w])-(?=\d)', 'мінус ', text)
    text = re.sub(r'\s*°\s*[CcСс]?', ' градусів', text)
    text = re.sub(r'\s*%', ' відсотків', text)

    def decimal(match):
        return number_to_words(int(match[1])) + ' кома ' + _digits(match[2])

    text = re.sub(r'(\d+)[.,](\d+)', decimal, text)
    return re.sub(r'\d+', lambda m: number_to_words(int(m[0])), text)
