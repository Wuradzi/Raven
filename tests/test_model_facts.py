"""Raven правдиво називає свої моделі (живий журнал 23.12.2026)."""
import unittest
from types import SimpleNamespace

from services.llm.self_facts import model_facts


def settings(**changes):
    values = {"llm_models": {"gemini": "gemini-x", "groq": "gpt-y", "ollama": "llama-z"}, "stt_backend": "groq",
              "stt_groq_model": "whisper-w", "tts_engine": "piper"}
    return SimpleNamespace(**{**values, **changes})


class ModelFactsTests(unittest.TestCase):
    def test_names_follow_the_current_settings_and_order(self):
        text = model_facts(settings(), ["gemini", "groq"])
        self.assertIn("основна мовна модель: gemini-x, Gemini від Google (хмара)", text)
        self.assertIn("резервні мовні моделі: gpt-y, через хмарний сервіс Groq", text)
        self.assertIn("розпізнавання мовлення: whisper-w, через хмарний сервіс Groq", text)
        self.assertIn("озвучення: Piper, локально", text)
        self.assertIn("основна мовна модель: gpt-y", model_facts(settings(), ["groq", "gemini"]))

    def test_only_active_parts_are_named(self):
        text = model_facts(settings(stt_backend="vosk", tts_engine="system"), ["ollama"])
        self.assertIn("llama-z, Ollama (локально на пристрої)", text)
        for absent in ("Piper", "whisper-w", "резервні"):
            self.assertNotIn(absent, text)

    def test_missing_settings_do_not_break_a_reply(self):
        self.assertIn("основна мовна модель: gemini", model_facts(SimpleNamespace(), ["gemini"]))

    def test_nothing_known_adds_nothing(self):
        self.assertEqual(model_facts(settings(stt_backend="vosk", tts_engine="system"), []), "")


if __name__ == "__main__":
    unittest.main()
