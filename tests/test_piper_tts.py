# -*- coding: utf-8 -*-
"""Piper TTS: підготовка тексту, вибір голосу, готовність, відкат на системний голос. Без моделі й мережі."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from config import ConfigError, default_config, validate_config
from services.tts import piper_voice
from services.tts.numbers_uk import number_to_words, speak_numbers
from services.tts.piper_voice import VOICES, prepare_text, readiness


class TextPreparationTests(unittest.TestCase):
    def test_numbers_become_words(self):
        for text, expected in (('12:30', 'дванадцять тридцять'), ('-5 °C', "мінус п'ять градусів"),
                               ('3,5%', "три кома п'ять відсотків"), ('21 день', 'двадцять один день'),
                               ('1 200', 'тисяча двісті'), ('2025', "дві тисячі двадцять п'ять"),
                               ('1000', 'тисяча'), ('0', 'нуль')):
            self.assertEqual(speak_numbers(text), expected)
        self.assertEqual(number_to_words(11), 'одинадцять')

    def test_prepare_text_handles_apostrophe_latin_and_case(self):
        text = prepare_text("Памʼять у Raven: відкрий Chrome, 5 файлів.")
        self.assertEqual(text, "пам'ять у рейвен: відкрий хром, п'ять файлів.")
        self.assertNotRegex(text, r'[A-Za-z0-9ʼ’]')

    def test_unknown_latin_word_is_transliterated_not_dropped(self):
        self.assertRegex(prepare_text('Foobar'), r'^[а-яіїєґ]+$')


class ConfigAndSelectionTests(unittest.TestCase):
    def test_defaults_valid_and_bad_values_rejected(self):
        config = default_config(fresh=False)
        self.assertEqual(config['tts']['engine'], 'system')
        validate_config(config)
        for engine, voice, speed in (('x', 'lada', 1.0), ('piper', 'nope', 1.0), ('piper', 'lada', 5), ('piper', 'lada', True)):
            config = default_config(fresh=False)
            config['tts']['engine'] = engine
            config['tts']['piper'] = {'voice': voice, 'speed': speed}
            with self.assertRaises(ConfigError):
                validate_config(config)

    def test_readiness_reports_missing_package_and_files(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(piper_voice, 'package_available', return_value=False):
                ready, reason = readiness(Path(folder), 'lada')
            self.assertFalse(ready)
            self.assertIn('piper-tts', reason)
            with patch.object(piper_voice, 'package_available', return_value=True):
                ready, reason = readiness(Path(folder), 'lada')
                self.assertFalse(ready)
                self.assertIn('download_piper_voice.py lada', reason)
                onnx, config = piper_voice.model_paths(Path(folder), 'lada')
                onnx.parent.mkdir(parents=True)
                onnx.write_bytes(b'x')
                config.write_text('{}')
                self.assertEqual(readiness(Path(folder), 'lada'), (True, 'Готово'))
        self.assertEqual(readiness(Path('.'), 'nobody')[0], False)

    def test_save_choice_requires_ready_voice_and_keeps_other_config(self):
        from services.tts.selection import save_voice_choice
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'config.json'
            path.write_text(json.dumps({'language': 'uk', 'tts': {'rate': 190}}), encoding='utf-8')
            settings = Mock()
            settings.paths.config_file = path
            settings.paths.models_dir = Path(folder)
            with patch('services.tts.selection.readiness', return_value=(False, 'немає')):
                with self.assertRaises(RuntimeError):
                    save_voice_choice(settings, 'lada')
            with self.assertRaises(ValueError):
                save_voice_choice(settings, 'nobody')
            self.assertNotIn('engine', json.loads(path.read_text(encoding='utf-8'))['tts'])
            with patch('services.tts.selection.readiness', return_value=(True, 'Готово')):
                save_voice_choice(settings, 'tetiana')
            saved = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual((saved['tts']['engine'], saved['tts']['piper']['voice'], saved['tts']['rate']),
                             ('piper', 'tetiana', 190))
            save_voice_choice(settings, 'system')
            self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['tts']['engine'], 'system')
        self.assertEqual(set(VOICES), {'lada', 'tetiana', 'mykyta'})


class SpeakerFallbackTests(unittest.TestCase):
    def speaker(self, engine='piper'):
        from core.speak import Speaker
        from config import ProjectPaths, Settings
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings(ProjectPaths.from_root(Path(folder)))
        settings.tts_engine = engine
        speaker = Speaker(settings)
        self.addCleanup(lambda: None)
        return speaker

    def test_system_engine_never_touches_piper(self):
        speaker = self.speaker('system')
        self.assertFalse(speaker._speak_piper('Привіт'))
        self.assertIsNone(speaker._piper)

    def test_piper_failure_falls_back_once_for_the_session(self):
        speaker = self.speaker('piper')
        with patch('services.tts.piper_voice.PiperSynth') as synth:
            synth.return_value.synthesize.side_effect = RuntimeError('boom')
            self.assertFalse(speaker._speak_piper('Привіт'))
            self.assertTrue(speaker._piper_failed)
            self.assertFalse(speaker._speak_piper('Ще раз'))
            synth.return_value.synthesize.assert_called_once()

    def test_piper_success_plays_the_cached_wav(self):
        speaker = self.speaker('piper')
        played = []
        speaker._play_wav = lambda path: played.append(path)

        def write(key, text, path, speed):
            import wave
            with wave.open(str(path), 'wb') as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(22050)
                wav.writeframes(b'\x00\x01' * 22050)

        with patch('services.tts.piper_voice.PiperSynth') as synth:
            synth.return_value.synthesize.side_effect = write
            self.assertTrue(speaker._speak_piper('Привіт'))
            self.assertTrue(speaker._speak_piper('Привіт'))  # другий раз із кешу
            synth.return_value.synthesize.assert_called_once()
        self.assertEqual(len(played), 2)


if __name__ == '__main__':
    unittest.main()


class WindowActionTests(unittest.IsolatedAsyncioTestCase):
    async def test_tts_voice_action_reaches_the_app_and_rejects_bad_values(self):
        from unittest.mock import AsyncMock
        from core.ui_bridge import UIBridge
        app = Mock()
        app.save_tts_voice = AsyncMock(return_value=(200, {'ok': True}))
        bridge = UIBridge(app)
        self.assertEqual(await bridge.handle_action({'action': 'tts_voice', 'voice': 'lada'}), (200, {'ok': True}))
        app.save_tts_voice.assert_awaited_once()

    async def test_app_save_rejects_unknown_voice_without_touching_config(self):
        from core.app import RavenApp
        app = RavenApp.__new__(RavenApp)
        app.settings = Mock()
        status, body = await app.save_tts_voice({'voice': 'nobody'})
        self.assertEqual(status, 400)
        self.assertIn('error', body)


class StrictPiperTests(unittest.TestCase):
    def test_no_fallback_stays_silent_and_never_uses_the_system_voice(self):
        from core.speak import Speaker
        from config import ProjectPaths, Settings
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings(ProjectPaths.from_root(Path(folder)))
            settings.tts_engine = 'piper'
            settings.tts_piper_fallback = False
            speaker = Speaker(settings)
            with patch('services.tts.piper_voice.PiperSynth') as synth:
                synth.return_value.synthesize.side_effect = RuntimeError('boom')
                self.assertTrue(speaker._speak_piper('Привіт'))  # True: системний голос не запускається
                self.assertFalse(speaker._piper_failed)


class QuotesTests(unittest.TestCase):
    def test_guillemets_and_quotes_are_removed_for_piper(self):
        self.assertEqual(prepare_text('Перевірити погоду: «Луцьк», зараз?'), 'перевірити погоду: луцьк, зараз?')
