# -*- coding: utf-8 -*-
"""01.12.2026: модель оцінює пряме прохання; непряма фраза дає питання, а не виконання."""
import unittest

from core.action_policy import _model_offer_allowed
from core.command_intent import CommandIntent
from core.natural_turn import framed_as_non_request


class ModelIntentOfferTests(unittest.TestCase):
    def test_conversational_phrase_without_leading_verb_may_be_offered(self):
        intent = CommandIntent('open_app', {'name': 'телеграм'})
        self.assertTrue(_model_offer_allowed(intent, 'мені б телеграм відкрити'))

    def test_negation_condition_quote_and_secrets_never_offered(self):
        intent = CommandIntent('open_app', {'name': 'телеграм'})
        for text in ('не відкривай телеграм', 'якщо хочеш відкрий телеграм', 'він сказав відкрий телеграм',
                     'відкрий «телеграм»', 'відкрий телеграм і знайди пароль'):
            with self.subTest(text=text):
                self.assertFalse(_model_offer_allowed(intent, text))
                self.assertTrue(framed_as_non_request(text))

    def test_bare_acceptance_or_refusal_is_not_an_offer_trigger(self):
        intent = CommandIntent('open_app', {'name': 'браузер'})
        for text in ('так', 'відміна', 'ні'):
            self.assertFalse(_model_offer_allowed(intent, text))

    def test_web_search_and_state_changing_tools_are_not_offered(self):
        for tool, args in (('web_search', {'query': 'борщ'}), ('prepare_workplace', {})):
            self.assertFalse(_model_offer_allowed(CommandIntent(tool, args), 'мені б борщ знайти'))


if __name__ == '__main__':
    unittest.main()
