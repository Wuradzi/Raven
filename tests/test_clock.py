"""Точний час і дата без моделі та правила звертання (живий журнал 23.12.2026)."""
import unittest
from datetime import datetime
from types import SimpleNamespace

from core.clock import clock_context, clock_reply
from core.processor import CommandProcessor
from services.llm.manager import SYSTEM_PROMPT
from services.tts.numbers_uk import speak_numbers

NOW = datetime(2026, 12, 23, 9, 5)


class ClockTests(unittest.TestCase):
    def test_time_questions(self):
        for text in ("Скільки зараз годин?", "Котра година?", "Рейвен, котра зараз година?", "Який зараз час?",
                     "Котра година", "«Котра година».", "Рейвен, скажи, будь ласка, котра година?", "Скажи час"):
            with self.subTest(text):
                self.assertEqual(clock_reply(text, NOW).response, "Зараз 09:05.")

    def test_date_questions(self):
        for text in ("Яка сьогодні дата?", "Яке сьогодні число?", "Який сьогодні день?",
                     "Який сьогодні день тижня?", "Рейвен, яка дата?", "Скажи дату"):
            with self.subTest(text):
                self.assertEqual(clock_reply(text, NOW).response, "Сьогодні середа, 23 грудня.")

    def test_other_phrases_go_to_the_model(self):
        for text in ("Скільки годин у добі?", "Котра година в Токіо?", "Нагадай о дев'ятій годині", "Час",
                     "Який час потрібен на дорогу?", "Який сьогодні день народження?", "Яка дата заснування ЛНТУ?"):
            with self.subTest(text):
                self.assertIsNone(clock_reply(text, NOW))

    def test_model_context_and_speech(self):
        self.assertEqual(clock_context(NOW), "середа, 23 грудня 2026 року, 09:05")
        for text, spoken in (("Зараз 09:05.", "Зараз дев'ята година п'ять хвилин."),
                             ("Зараз 21:42.", "Зараз двадцять перша година сорок дві хвилини."),
                             ("Зараз 12:00.", "Зараз дванадцята година."),
                             ("Сьогодні середа, 23 грудня.", "Сьогодні середа, двадцять третє грудня."),
                             ("Сьогодні п'ятниця, 1 січня.", "Сьогодні п'ятниця, перше січня."),
                             ("Сьогодні субота, 30 листопада.", "Сьогодні субота, тридцяте листопада.")):
            with self.subTest(text):
                self.assertEqual(speak_numbers(text), spoken)

    def test_damaged_speech_gets_no_local_answer(self):
        processor = CommandProcessor.__new__(CommandProcessor)
        processor.services = {"enabled_skills": {"system"}}
        clean, damaged = (SimpleNamespace(explicit_local_request=value) for value in (True, False))
        self.assertIsNotNone(processor._clock_turn("Команда котра година", clean, "chat"))
        self.assertIsNone(processor._clock_turn("Котра година?", damaged, "chat"))

    def test_prompt_rules(self):
        self.assertIn("лише на «ти»", SYSTEM_PROMPT)
        self.assertIn("Не завершуй відповідь пропозицією допомоги", SYSTEM_PROMPT)
