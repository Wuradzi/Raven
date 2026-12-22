"""Файл пам'яті info.txt: запис під диктовку, читання за означенням, забування."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from core.models import TurnEnvelope
from services.storage.knowledge_import import plan_import
from services.storage.knowledge_store import KnowledgeStore
from skills.memory.knowledge import imported_file_request
from skills.memory.memo import parse_memo
from tests.processor_gate_matrix import build


class PhraseTests(unittest.TestCase):
    def test_write_phrases_keep_only_the_fact(self):
        for text in ("Запиши у файл info.txt, я живу у місті Луцьк.",
                     "Рейвен запишив файл знань, я живу у місті Луцьк.",
                     "Запиши у файл пам'яті, що я живу у місті Луцьк",
                     "Запиши інформацію у файл пам’яті: я живу у місті Луцьк",
                     "Додай до пам'яті інформацію, що я живу у місті Луцьк" .replace("до пам'яті", "у пам'ять"),
                     "Запиши, що я живу у місті Луцьк, у файл пам'яті"):
            with self.subTest(text=text):
                self.assertEqual(parse_memo(text), "я живу у місті Луцьк")

    def test_place_without_a_fact_and_other_phrases(self):
        self.assertEqual(parse_memo("Запиши у файл пам'яті"), "")
        for text in ("Запиши нотатку: купити хліб", "Прочитай файл пам'яті", "Що у файлі пам'яті?",
                     "Знайди файл info.txt", "Запиши у файл звіт.txt привіт"):
            with self.subTest(text=text):
                self.assertIsNone(parse_memo(text))

    def test_reading_by_designation(self):
        names = ["info.txt", "розклад.txt"]
        for text in ("Прочитай файл пам'яті", "Що у файлі пам'яті?", "Що записано у файлі знань?"):
            with self.subTest(text=text):
                self.assertEqual(imported_file_request(text, names), "info.txt")
        self.assertEqual(imported_file_request("Прочитай файл розклад", names), "розклад.txt")
        self.assertIsNone(imported_file_request("Запиши у файл info.txt, що я живу в Луцьку", names))


class MemoryFileTurnTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "knowledge" / "info.txt"
        self.path.parent.mkdir()
        self.path.write_text("Мені 22 роки.\nМене звати Тарас", encoding="utf-8")
        self.store = KnowledgeStore(Path(temp.name) / "base.json", import_folder=self.path.parent)
        self.store.apply_import(plan_import(self.path.parent, {}))
        self.processor, _router, self.llm, self.memory, _speaker = build("chat", True)
        self.memory.all.return_value = []
        self.llm.new_conversation = Mock()
        self.memory.clear = Mock()
        self.processor.services["knowledge"] = self.store
        self.confirm = AsyncMock(return_value=True)

    async def say(self, text, **quality):
        values = {"stt_engine": "groq", "confidence": 0.0, "confidence_available": False,
                  "action_eligible": True, "cloud_trusted": True, **quality}
        turn = TurnEnvelope(turn_id="t", session_id="s", source="voice", text=text, transcript=text, **values)
        return await self.processor.process(turn, self.confirm)

    def text(self):
        return self.path.read_text(encoding="utf-8")

    async def test_dictated_fact_is_confirmed_appended_and_found(self):
        result = await self.say("Запиши у файл пам'яті, що я живу у місті Луцьк")
        self.assertEqual(result.data["command_type"], "memo_add")
        self.assertIn("я живу у місті Луцьк", str(self.confirm.await_args.args[0]))
        self.assertEqual(self.text(), "Мені 22 роки.\nМене звати Тарас\nя живу у місті Луцьк.\n")
        self.assertIn("Луцьк", self.store.search("У якому місті я живу?")[0]["text"])
        self.llm.converse.assert_not_awaited()

    async def test_plain_remember_uses_the_same_file(self):
        await self.say("Запам'ятай, що мій керівник Гринюк")
        self.assertIn("мій керівник Гринюк.", self.text())
        self.memory.remember.assert_not_called()

    async def test_refusal_secret_and_damaged_speech_write_nothing(self):
        before = self.text()
        self.confirm.return_value = False
        await self.say("Запам'ятай, що я живу в Луцьку")
        self.confirm.return_value = True
        self.confirm.reset_mock()
        await self.say("Запиши у файл пам'яті: мій пароль qwerty123")
        await self.say("Запам'ятай, що я живу в Луцьку", action_eligible=False, recognition_unreliable=True)
        self.confirm.assert_not_awaited()
        self.assertEqual(self.text(), before)

    async def test_two_step_dictation_lasts_one_turn(self):
        self.assertEqual((await self.say("Запиши у файл пам'яті")).data["command_type"], "memo_prompt")
        await self.say("Я навчаюсь у ЛНТУ")
        self.assertIn("Я навчаюсь у ЛНТУ.", self.text())
        self.confirm.reset_mock()
        await self.say("Я люблю каву")
        self.confirm.assert_not_awaited()

    async def test_question_or_cancel_after_prompt_is_not_written(self):
        before = self.text()
        for reply in ("Яка погода?", "Скасуй"):
            await self.say("Запиши у файл пам'яті")
            await self.say(reply)
        self.confirm.assert_not_awaited()
        self.assertEqual(self.text(), before)

    async def test_duplicate_is_not_written_twice(self):
        await self.say("Запам'ятай, мене звати Тарас")
        self.assertEqual(self.text().casefold().count("тарас"), 1)

    async def test_forget_removes_the_line_and_the_index(self):
        result = await self.say("Забудь про роки")
        self.assertEqual(result.data["command_type"], "memo_forget")
        self.assertEqual(self.text(), "Мене звати Тарас\n")
        self.llm.new_conversation.assert_called_once()  # факт не лишається в історії діалогу
        await self.say("Забудь про Тараса")
        self.assertEqual(self.store.entries(), [])

    async def test_reference_phrases_use_the_same_file(self):
        await self.say("Додай у базу знань: бібліотека працює до шостої")
        await self.say("Запам'ятай як довідку: Кафедра: корпус 7")
        self.assertIn("бібліотека працює до шостої.\nКафедра: корпус 7.\n", self.text())
        await self.say("Забудь довідку про кафедру")
        self.assertNotIn("корпус", self.text())
        self.assertEqual({e["source"]["kind"] for e in self.store.entries()}, {"file"})

    async def test_clear_needs_consent_and_empties_file_index_and_facts(self):
        self.confirm.return_value = False
        await self.say("Забудь усе")
        self.assertIn("Тарас", self.text())
        self.confirm.return_value = True
        self.assertEqual((await self.say("Забудь усе")).data["command_type"], "memo_clear")
        self.assertEqual((self.text(), self.store.entries()), ("", []))
        self.memory.clear.assert_called_once()

    async def test_topic_removes_only_its_line(self):
        self.path.write_text("Бібліотека ЛНТУ працює до 18.\nя навчаюсь у ЛНТУ.\n", encoding="utf-8")
        await self.say("Забудь про навчання")
        self.assertEqual(self.text(), "Бібліотека ЛНТУ працює до 18.\n")

    async def test_unknown_topic_and_pointer_change_nothing(self):
        before = self.text()
        self.assertIn("не знайшов", (await self.say("Забудь про корпус")).response)
        await self.say("Запам'ятай це")
        self.confirm.assert_not_awaited()
        self.llm.new_conversation.assert_not_called()
        self.assertEqual(self.text(), before)

    async def test_vanished_file_is_never_replaced(self):
        self.path.unlink()
        result = await self.say("Запам'ятай, що я живу в Луцьку")
        self.assertEqual(result.data["command_type"], "memo_rejected")
        self.assertFalse(self.path.exists())
        self.assertEqual(len(self.store.entries()), 1)

    async def test_memory_list_reads_the_file(self):
        self.assertIn("Тарас", (await self.say("Що ти пам'ятаєш про мене?")).response)


if __name__ == "__main__":
    unittest.main()
