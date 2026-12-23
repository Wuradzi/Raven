"""Raven говорить про себе в чоловічому роді (живий журнал 23.12.2026: «Готова допомагати вам»)."""
import unittest

from services.llm.manager import SYSTEM_PROMPT


class PersonaGenderTests(unittest.TestCase):
    def test_system_prompt_sets_masculine_self_reference(self):
        prompt = SYSTEM_PROMPT.format(assistant_name="Рейвен") if "{assistant_name}" in SYSTEM_PROMPT else SYSTEM_PROMPT
        self.assertIn("Про себе завжди говори в чоловічому роді", prompt)
