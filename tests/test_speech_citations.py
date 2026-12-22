"""Номери джерел вебвідповіді видно на екрані, але голос їх не читає."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.speak import Speaker
from core.speech_text import without_citations


class SpeechCitationTests(unittest.IsolatedAsyncioTestCase):
    async def test_screen_keeps_numbers_and_voice_skips_them(self):
        answer = "Перший факт. Джерела: 1, 3.\n\nДругий факт. Джерела: 2."
        speaker = Speaker.__new__(Speaker)
        speaker.generation, speaker._closing, speaker.on_text = 0, False, Mock()
        speaker.platform = SimpleNamespace(supports=lambda _name: True)
        speaker._queue = asyncio.Queue()
        with patch("core.speak.console_print"):
            await speaker.say(answer)
        spoken = [speaker._queue.get_nowait().text for _ in range(speaker._queue.qsize())]
        self.assertEqual(spoken, ["Перший факт.", "Другий факт."])
        speaker.on_text.assert_called_once_with(answer)

    def test_ordinary_text_about_sources_is_untouched(self):
        for text in ("Джерела: книги й статті.", "Джерело: сервіс wttr.in.", "Джерела: 3 книги."):
            self.assertEqual(without_citations(text), text)
