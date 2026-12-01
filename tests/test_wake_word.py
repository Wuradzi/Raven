# -*- coding: utf-8 -*-
import unittest

from config import validate_config, default_config, ConfigError
from core.wake_word import WakeWordGate, split_wake_word


class WakeWordTests(unittest.TestCase):
    def test_disabled_gate_passes_everything_unchanged(self):
        gate = WakeWordGate(False)
        self.assertEqual(gate.accept('відкрий телеграм', 0), 'відкрий телеграм')

    def test_requires_name_then_strips_it(self):
        gate = WakeWordGate(True, 20)
        self.assertIsNone(gate.accept('відкрий телеграм', 0))
        self.assertEqual(gate.accept('Рейвен, відкрий телеграм', 1), 'відкрий телеграм')

    def test_tolerates_stt_variants_but_not_other_words(self):
        for word in ('Рейвін', 'Ревен', 'Рейвена', 'Raven', 'Райвен'):
            self.assertTrue(split_wake_word(word + ' привіт')[0], word)
        for word in ('Рівень', 'Реверс', 'Ребро', 'Петро', 'Рейс'):
            self.assertFalse(split_wake_word(word + ' привіт')[0], word)

    def test_name_must_open_the_phrase(self):
        self.assertFalse(split_wake_word('скажи Рейвен привіт')[0])

    def test_only_the_name_opens_the_window_and_returns_empty(self):
        gate = WakeWordGate(True, 20)
        self.assertEqual(gate.accept('Рейвен', 0), '')
        self.assertEqual(gate.accept('яка погода', 5), 'яка погода')

    def test_window_expires_and_is_extended_by_touch(self):
        gate = WakeWordGate(True, 20)
        gate.accept('Рейвен привіт', 0)
        self.assertEqual(gate.accept('ще раз', 19), 'ще раз')
        self.assertIsNone(gate.accept('пізно', 40))
        gate.touch(100)
        self.assertEqual(gate.accept('після відповіді', 110), 'після відповіді')

    def test_config_defaults_valid_and_rejects_bad_values(self):
        config = default_config(fresh=False)
        self.assertEqual(config['wake_word'], {'enabled': False, 'window_seconds': 20})
        validate_config(config)
        for bad in ({'enabled': 'yes', 'window_seconds': 20}, {'enabled': True, 'window_seconds': -1},
                    {'enabled': True, 'window_seconds': True}):
            config = default_config(fresh=False)
            config['wake_word'] = bad
            with self.assertRaises(ConfigError):
                validate_config(config)


if __name__ == '__main__':
    unittest.main()
