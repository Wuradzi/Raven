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


class WindowAfterSpeechTests(unittest.IsolatedAsyncioTestCase):
    async def test_window_is_extended_when_speech_ends(self):
        import asyncio
        from types import SimpleNamespace
        from core.app import RavenApp
        release = asyncio.Event()

        class Speaker:
            async def wait_until_idle(self):
                await release.wait()

        gate = WakeWordGate(True, 20.0)
        app = SimpleNamespace(speaker=Speaker(), _wake_gate=lambda: gate)
        RavenApp._touch_wake_after_speech(app)
        self.assertEqual(gate._open_until, 0.0)       # поки Raven говорить, нічого не продовжено
        release.set()
        await asyncio.sleep(0.01)
        self.assertGreater(gate._open_until, 0.0)     # після кінця озвучення вікно відкрито

    async def test_disabled_gate_schedules_nothing(self):
        from types import SimpleNamespace
        from core.app import RavenApp
        app = SimpleNamespace(speaker=None, _wake_gate=lambda: WakeWordGate(False))
        RavenApp._touch_wake_after_speech(app)
        self.assertFalse(getattr(app, '_wake_tasks', None))


class BargeInTests(unittest.TestCase):
    def test_only_adjacent_wake_plus_stop_word_matches(self):
        from core.barge_in import is_stop_phrase
        for text in ("рейвен стоп", "Рейвен, стоп", "рейвен стопи", "рейвен зупинись", "ну рейвен замовкни", "рейвен досить"):
            self.assertTrue(is_stop_phrase(text), text)
        # Голе «стоп» не спрацьовує: Raven сам може вимовити це слово.
        for text in ("", "рейвен", "стоп", "зупинись", "скажіть стоп", "рейвен [unk] стоп", "стоп рейвен"):
            self.assertFalse(is_stop_phrase(text), text)

    def test_disabled_by_default_and_validated(self):
        from config import default_config, validate_config, ConfigError
        config = default_config()
        self.assertIs(config["barge_in"]["enabled"], False)
        config["barge_in"]["enabled"] = "yes"
        with self.assertRaises(ConfigError):
            validate_config(config)

    def test_monitor_without_a_model_never_starts(self):
        from pathlib import Path
        from core.barge_in import BargeInMonitor
        monitor = BargeInMonitor(Path("/nonexistent/vosk"))
        monitor.start()
        self.assertFalse(monitor.running)
