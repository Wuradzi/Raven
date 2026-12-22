"""Живий тест 22.12.2026: імпортований файл був у базі, але Raven не знаходив його й не читав."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from core.models import TurnEnvelope
from services.storage.knowledge_import import plan_import
from services.storage.knowledge_store import KnowledgeStore
from skills.memory.knowledge import SPOKEN_FILE_LIMIT, imported_file_reply, imported_file_request
from core.app import RavenApp
from tests.processor_gate_matrix import build


class _Files(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "knowledge"
        self.folder.mkdir()
        self.store = KnowledgeStore(Path(temp.name) / "base.json", import_folder=self.folder)

    def load(self, name, text):
        (self.folder / name).write_text(text, encoding="utf-8")
        self.store.apply_import(plan_import(self.folder, self.store.imported_files()))


class PersonalQuestionSearchTests(_Files):
    def test_age_and_name_questions_find_the_file(self):
        self.load("info.txt", "Мене звати Тарас.\nМені 30 років")
        for text in ("Скільки мені років?", "С кельки мені років.", "Який мій вік?", "Як мене звати?"):
            with self.subTest(text=text):
                self.assertEqual(len(self.store.search(text)), 1)

    def test_word_forms_of_year_match(self):
        self.load("info.txt", "Мені 22 роки")
        self.assertEqual(len(self.store.search("Скільки мені років?")), 1)

    def test_one_keyword_is_not_enough_for_other_questions(self):
        self.load("info.txt", "Мене звати Тарас.\nМені 30 років")
        for text in ("Скільки років Землі?", "Скільки років?", "Скільки років моєму місту?", "Розкажи мені казку"):
            with self.subTest(text=text):
                self.assertEqual(self.store.search(text), [])


class FileRequestTests(_Files):
    def test_live_phrases_name_the_file(self):
        for text in ("Що знаходиться всередині файлу info.txt.", "Рейвен, прочитай минифайл info.txt.",
                     "Прочитай файл info", "Прочитайте info txt"):
            with self.subTest(text=text):
                self.assertEqual(imported_file_request(text, ["info.txt"]), "info.txt")
        self.assertEqual(imported_file_request("info.txt", ["info.txt"], bare=True), "info.txt")

    def test_other_phrases_are_not_file_requests(self):
        for text in ("info.txt", "Прочитай info", "Видали файл info.txt", "Прочитай файл myinfo.txt",
                     "Що таке інформатика?", "Прочитай файл звіт.txt"):
            with self.subTest(text=text):
                self.assertIsNone(imported_file_request(text, ["info.txt"]))

    def test_long_file_is_cut_and_says_so(self):
        self.load("info.txt", "слово " * 400)
        reply = imported_file_reply(self.store, "info.txt").response
        self.assertLess(len(reply), SPOKEN_FILE_LIMIT + 60)
        self.assertIn("Це початок файлу", reply)


class FileTurnTests(_Files, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.load("info.txt", "Мене звати Тарас.")
        self.processor, _router, self.llm, _memory, _speaker = build("chat", True)
        self.processor.services["knowledge"] = self.store

    async def ask(self, text, **quality):
        turn = TurnEnvelope(turn_id="t", session_id="s", source="voice", text=text, transcript=text, **quality)
        return await self.processor.process(turn, AsyncMock(return_value=True), source="voice")

    async def test_clean_request_is_answered_locally(self):
        result = await self.ask("Прочитай файл info.txt", stt_engine="groq", confidence=0.0,
                                confidence_available=False, action_eligible=True, cloud_trusted=True)
        self.assertEqual(result.data["command_type"], "knowledge_file")
        self.assertIn("Тарас", result.response)
        self.llm.converse.assert_not_awaited()

    async def test_damaged_speech_reads_nothing(self):
        result = await self.ask("Прочитай файл info.txt", stt_engine="groq", confidence=0.0,
                                confidence_available=False, action_eligible=False, recognition_unreliable=True)
        self.assertNotIn("Тарас", result.response)


class AutomaticImportTests(_Files, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.app = object.__new__(RavenApp)

    async def sync(self, seen=None):
        return await self.app._sync_knowledge(self.store, self.folder, seen)

    async def test_new_and_changed_files_are_read_without_a_command(self):
        (self.folder / "info.txt").write_text("Мені 30 років", encoding="utf-8")
        seen = await self.sync()
        self.assertEqual([e["text"] for e in self.store.entries()], ["Мені 30 років"])
        (self.folder / "info.txt").write_text("Мені 31 рік, оновлено", encoding="utf-8")
        await self.sync(seen)
        self.assertEqual([e["text"] for e in self.store.entries()], ["Мені 31 рік, оновлено"])

    async def test_unchanged_folder_is_not_read_again(self):
        self.load("info.txt", "Мені 30 років")
        seen = await self.sync()
        with patch("services.storage.knowledge_import.plan_automatic_import") as plan:
            self.assertEqual(await self.sync(seen), seen)
        plan.assert_not_called()

    async def test_vanished_file_and_secret_file_change_nothing(self):
        self.load("info.txt", "Мені 30 років")
        (self.folder / "info.txt").unlink()
        (self.folder / "key.txt").write_text("мій пароль: qwerty123", encoding="utf-8")
        await self.sync()
        self.assertEqual([e["source"]["name"] for e in self.store.entries()], ["info.txt"])

    async def test_sync_failure_does_not_stop_core(self):
        self.app.services, self.app.running = {"knowledge": self.store}, True

        async def fail(*_args):
            self.app.running = False
            raise OSError("disk")
        self.app._sync_knowledge = fail
        with patch("core.app.KNOWLEDGE_SYNC_SECONDS", 0), self.assertLogs("core.app", "ERROR"):
            await self.app._knowledge_loop()


class FileContextTests(FileTurnTests):
    async def context(self, text, consent):
        self.processor.settings.knowledge_cloud_files = consent
        self.llm.converse.reset_mock()
        await self.ask(text, stt_engine="groq", confidence=0.0, confidence_available=False,
                       action_eligible=True, cloud_trusted=True)
        return self.llm.converse.await_args.kwargs.get("knowledge_context")

    async def test_user_question_without_shared_words_gets_short_files_only_with_consent(self):
        self.assertIn("Тарас", str(await self.context("Що ти знаєш про мене?", True)))
        self.assertIsNone(await self.context("Що ти знаєш про мене?", False))
        self.assertIsNone(await self.context("Розкажи про космос", True))


if __name__ == "__main__":
    unittest.main()
