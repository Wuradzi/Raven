from datetime import datetime

import pytest

from raven import phrases


@pytest.mark.parametrize(("text", "called", "rest"), [
    ("Рейвен, котра година?", True, "котра година?"), ("Рейван котра година.", True, "котра година"),
    ("Рівен стоп.", True, "стоп"),
    ("Рей, Івен. Стоп.", True, "Стоп"), ("Гей, Рейвен, привіт", True, "привіт"), ("Так, Рейвен", True, "Так"),
    ("Котра година, Рейвен?", True, "Котра година"), ("Рейвен", True, ""), ("Яка погода в Рівне", False, None),
    ("Я вчора говорив про Рейвена з другом довго", False, None), ("Відкрий калькулятор", False, None)])
def test_wake(text, called, rest):
    found, value = phrases.strip_wake(text)
    assert found is called
    if called:
        assert value == rest


@pytest.mark.parametrize("text", ["то", "Та", "Так, а чому?", "Можна пізніше", "", "Так не треба", "Добре розкажи казку",
                                  "Скасуй"])
def test_doubtful_is_never_consent(text):
    assert phrases.consent(text, "Скасувати «чай»?") is not True


def test_consent_with_words_of_the_question():
    assert phrases.consent("Так, скасуй", "Скасувати «чай», завтра о 09:00?") is True


@pytest.mark.parametrize("text", ["стоп", "Рейвен, стоп!", "Замовкни, будь ласка"])
def test_stop(text):
    assert phrases.is_stop(text)


@pytest.mark.parametrize("text", ["", "Дякую за перегляд!", "Rozpocznę nową rozmową.", "But", "Субтитри створив"])
def test_noise_is_not_speech(text):
    assert not phrases.looks_like_speech(text)


def test_clock():
    now = datetime(2026, 12, 23, 9, 5)
    assert phrases.clock_answer("А скажи, котра зараз година?", now) == "Зараз 09:05."
    assert phrases.clock_answer("Який сьогодні день?", now) == "Сьогодні середа, 23 грудня."
    assert phrases.clock_answer("Котра година в Токіо?", now) is None


@pytest.mark.parametrize("text", ["Запусти Bridge Constructor.", "Відкрий Google Chrome", "Відкрий Visual Studio Code"])
def test_long_english_names_are_speech(text):
    """Жива розмова 29.12.2026: такі команди двічі відкинуто як шум."""
    assert phrases.looks_like_speech(text)


@pytest.mark.parametrize("text", [
    "Звертайся, якщо ще щось знадобиться.", "Якщо потрібно ще щось — дай знати.", "Чим ще можу допомогти?",
    "Якщо є конкретні побажання — дай знати.", "Коли будеш готовий до музики, дай знати.", "Що ще тебе цікавить?",
    "Завжди радий допомогти!", "Можу допомогти з чимось іншим?", "Звертайся!"])
def test_template_endings(text):
    assert phrases.is_closing(text)


@pytest.mark.parametrize("text", [
    "Будь ласка.", "Що саме цікавить?", "Чим займемося?", "Дай знати Олі, що зустріч о шостій.", "Смачних круасанів.",
    "Скажи, для якого міста.", "Якщо тісто липне, додай борошна.", "Зателефонувати їй зараз?", "Що тобі цікаво?"])
def test_real_sentences_are_kept(text):
    assert not phrases.is_closing(text)
