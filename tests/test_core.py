"""Сховище, пам'ять, налаштування, інструменти та мовні моделі без мережі."""

import asyncio
import json
import time
import zipfile
from datetime import datetime, timedelta

import httpx
import pytest
from conftest import Bench

from raven.llm import LLMError, Router, Text, ToolCall
from raven.llm.anthropic import convert
from raven.llm.openai_compat import fit
from raven.memory import Memory
from raven.settings import Secrets, Settings, SettingsStore
from raven.store import Store, next_due
from raven.system.base import App, find_app
from raven.tools import ToolError
from raven.tools.files import Files, excerpt, read_text
from raven.tools.planner import evaluate
from raven.tools.web import ensure_public, page_text


# --- сховище ---
def test_reminders_survive_restart_and_fire_once(tmp_path):
    path = tmp_path / "r.sqlite3"
    store = Store(path)
    start = datetime(2026, 12, 25, 9).timestamp()
    store.add_reminder("чай", start)
    store.add_reminder("зарядка", start, "daily")
    store.close()
    store = Store(path)
    assert {item.text for item in store.take_due(start + 500)} == {"чай", "зарядка"}
    assert store.take_due(start + 500) == []
    assert [item.text for item in store.reminders()] == ["зарядка"]


def test_repeats():
    friday = datetime(2026, 12, 25, 9).timestamp()
    assert datetime.fromtimestamp(next_due(friday, "weekdays", friday)) == datetime(2026, 12, 28, 9)
    assert datetime.fromtimestamp(next_due(friday, "weekly", friday + 86400 * 20)) == datetime(2027, 1, 15, 9)


def test_new_conversation_starts_clean_and_is_remembered(tmp_path):
    store = Store(tmp_path / "c.sqlite3")
    store.add_message("user", "старе")
    store.new_conversation()
    store.close()
    assert Store(tmp_path / "c.sqlite3").messages() == []


# --- пам'ять ---
def test_memory_roundtrip():
    memory = Memory()
    assert memory.remember("Мене звати Владислав") == "Запам'ятав."
    assert memory.remember("мене звати владислав") == "Я це вже пам'ятаю."
    memory.remember("Навчаюся в університеті ЛНТУ")
    assert memory.matching("університет") == ["Навчаюся в університеті ЛНТУ"]
    assert memory.matching("") == memory.matching("я в") == []
    assert memory.forget(["Навчаюся в університеті ЛНТУ"]) == 1
    assert memory.facts() == ["Мене звати Владислав"]


@pytest.mark.parametrize("fact", ["Мій пароль qwerty", "Картка 4111 1111 1111 1111", "ключ gsk_abcdefghijklmnop1234"])
def test_memory_refuses_secrets(fact):
    with pytest.raises(ValueError):
        Memory().remember(fact)


def test_forget_removes_only_shown_lines():
    async def scenario():
        from conftest import call

        bench = Bench([call("forget", query="кава")])
        bench.memory.remember("Люблю каву без цукру")
        bench.memory.remember("Живу в Луцьку")
        assert "Люблю каву без цукру" in await bench.ask("Забудь про каву")
        await bench.ask("так")
        return bench.memory.facts()

    assert asyncio.run(scenario()) == ["Живу в Луцьку"]


# --- налаштування ---
def test_broken_settings_do_not_block_start(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{oops", encoding="utf-8")
    assert SettingsStore(path).current == Settings()
    assert path.with_suffix(".broken.json").exists()


def test_settings_are_clamped():
    value = Settings.from_dict({"voice": "x", "speech_speed": 99, "followup_seconds": "a", "llm_order": ["groq", "?"],
                                "future": 1})
    assert (value.voice, value.speech_speed, value.followup_seconds) == ("mykyta", 2.0, 15)
    assert value.llm_order[0] == "groq" and len(value.llm_order) == 5


def test_secrets_file_is_private(tmp_path):
    secrets = Secrets(fallback=tmp_path / "s.json")
    secrets.set("groq", " key ")
    assert Secrets(fallback=tmp_path / "s.json").get("groq") == "key"
    import sys

    if sys.platform != "win32":
        assert (tmp_path / "s.json").stat().st_mode & 0o077 == 0
    secrets.set("groq", "")
    assert Secrets(fallback=tmp_path / "s.json").get("groq") == ""


# --- програми й файли ---
def test_find_app():
    apps = [App("Calculator", "1"), App("Microsoft Word", "2"), App("Google Chrome", "3"), App("Visual Studio Code", "4")]
    names = {query: getattr(find_app(query, apps), "name", None)
             for query in ("калькулятор", "ворд", "хром", "chrome", "calculater", "код", "фотошоп", "")}
    assert names == {"калькулятор": "Calculator", "ворд": "Microsoft Word", "хром": "Google Chrome",
                     "chrome": "Google Chrome", "calculater": "Calculator", "код": "Visual Studio Code",
                     "фотошоп": None, "": None}


@pytest.fixture
def files(tmp_path):
    folder, knowledge = tmp_path / "docs", tmp_path / "know"
    folder.mkdir()
    knowledge.mkdir()
    with zipfile.ZipFile(folder / "тест.docx", "w") as archive:
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
                         '2006/main"><w:p><w:r><w:t>Перший</w:t></w:r><w:r><w:t> рядок</w:t></w:r></w:p></w:document>')
    (folder / "звіт за рік.txt").write_bytes("Прибуток зріс".encode("cp1251"))
    return Files([folder], knowledge)


@pytest.mark.parametrize("query", ["тест.docx", "тест", "Тест docx"])
def test_document_with_or_without_extension(files, query):
    """Дефект 0.1: «Прочитай документ тест.docx» не знаходив файла."""
    assert read_text(files.one(query)) == "Перший рядок"


def test_inflected_file_name_and_legacy_encoding(files):
    assert read_text(files.one("звіт рік")) == "Прибуток зріс"


def test_file_outside_user_folders_is_refused(files):
    with pytest.raises(ToolError):
        files.one("/etc/hosts")


def test_scripts_are_not_opened():
    async def scenario():
        from conftest import call

        from raven import paths

        (paths.knowledge_dir() / "bad.command").write_text("x", encoding="utf-8")
        bench = Bench([call("open_file", name="bad")], "Не відкриваю.")
        await bench.ask("Відкрий файл bad")
        return bench

    bench = asyncio.run(scenario())
    assert bench.system.log == []
    assert "запускай сам" in bench.router.requests[1][0][-1]["content"]


def test_long_document_excerpt_contains_relevant_part():
    value, shortened = excerpt("вступ " * 3000 + "Відповідальний за бюджет Іваненко. " + "хвіст " * 3000, "хто за бюджет")
    assert shortened and "Іваненко" in value and len(value) < 16000


# --- обчислення, нагадування ---
@pytest.mark.parametrize(("text", "value"), [("2+2*2", 6), ("2^10", 1024), ("sqrt(16)/4", 1), ("-(3)", -3)])
def test_calculator(text, value):
    assert evaluate(text) == value


@pytest.mark.parametrize("text", ["__import__('os')", "9**9**9", "1/0", "a.b", "[1]*9", "10**400"])
def test_calculator_refuses(text):
    with pytest.raises(ToolError):
        evaluate(text)


def test_reminder_time_rules():
    async def scenario():
        bench = Bench()
        tool = bench.registry.get("set_reminder")
        soon = (datetime.now() + timedelta(hours=2)).isoformat(timespec="minutes")
        assert "Нагадаю" in (await tool(tool.parse(json.dumps({"text": "чай", "at": soon})))).text
        with pytest.raises(ToolError, match="минув"):
            await tool({"text": "чай", "at": "2020-01-01T10:00"})
        assert abs(bench.store.reminders()[0].due - time.time() - 7200) < 61

    asyncio.run(scenario())


# --- інтернет ---
@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://192.168.0.1/", "file:///etc/passwd", "http://[::1]/",
                                 "http://169.254.169.254/latest", "http://a@8.8.8.8/"])
def test_local_network_is_closed(url):
    with pytest.raises(ToolError):
        asyncio.run(ensure_public(url))


def test_page_text_drops_scripts_and_menus():
    title, value = page_text("<title>Т</title><nav>меню</nav><p>Один</p><script>x()</script><p>Два &amp; три</p>")
    assert (title, value) == ("Т", "Один\nДва & три")


# --- мовні моделі ---
def sse(*chunks):
    return "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n"


def delta(**value):
    return {"choices": [{"delta": value}]}


def router(handler, keys=("gemini", "groq")):
    secrets = Secrets()
    for name in keys:
        secrets._cache[name] = "k"
    settings = Settings(llm_models={"gemini": "g", "groq": "q", "openai": "", "anthropic": "", "ollama": ""})
    return Router(lambda: settings, secrets, httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def collect(target, messages=None):
    return [event async for event in target.stream(messages or [{"role": "user", "content": "?"}], [])]


def test_failover_on_limit_and_cooldown():
    seen = []

    def handler(request):
        seen.append(request.url.host)
        if "google" in request.url.host:
            return httpx.Response(429, headers={"retry-after": "30"})
        return httpx.Response(200, text=sse(delta(content="Так")))

    async def scenario():
        target = router(handler)
        assert await collect(target) == [Text("Так")]
        await collect(target)

    asyncio.run(scenario())
    assert [host.split(".")[-2] for host in seen] == ["googleapis", "groq", "groq"]


def test_no_failover_after_first_text():
    def handler(request):
        assert "google" in request.url.host
        return httpx.Response(200, text=sse(delta(content="Поча"), {"error": {"code": 500}}))

    async def scenario():
        parts = []
        with pytest.raises(LLMError):
            async for event in router(handler).stream([{"role": "user", "content": "?"}], []):
                parts.append(event)
        return parts

    assert asyncio.run(scenario()) == [Text("Поча")]


def test_tool_calls_split_and_whole():
    split = sse(delta(tool_calls=[{"index": 0, "id": "a", "function": {"name": "x", "arguments": '{"q":'}}]),
                delta(tool_calls=[{"index": 0, "function": {"arguments": "1}"}}]),
                delta(tool_calls=[{"index": 1, "id": "b", "function": {"name": "y", "arguments": "{}"}}]))
    whole = sse(delta(tool_calls=[{"id": "a", "function": {"name": "x", "arguments": '{"q":1}'},
                                   "extra_content": {"google": {"thought_signature": "s"}}}]),
                delta(tool_calls=[{"id": "b", "function": {"name": "y", "arguments": "{}"}}]))
    first = asyncio.run(collect(router(lambda request: httpx.Response(200, text=split))))
    second = asyncio.run(collect(router(lambda request: httpx.Response(200, text=whole))))
    assert first == [ToolCall("a", "x", '{"q":1}'), ToolCall("b", "y", "{}")]
    assert [item.id for item in second] == ["a", "b"] and second[0].extra["google"]["thought_signature"] == "s"


def test_signature_goes_only_to_gemini():
    bodies = {}

    def handler(request):
        bodies[request.url.host] = json.loads(request.content)
        return httpx.Response(503) if "google" in request.url.host else httpx.Response(200, text=sse(delta(content="ок")))

    call = ToolCall("a", "x", "{}", {"google": {"thought_signature": "s"}}).message()
    messages = [{"role": "user", "content": "?"}, {"role": "assistant", "content": None, "tool_calls": [call]},
                {"role": "tool", "tool_call_id": "a", "content": "1"}]
    asyncio.run(collect(router(handler), messages))
    sent = {host: body["messages"][1]["tool_calls"][0] for host, body in bodies.items()}
    assert "extra_content" in sent["generativelanguage.googleapis.com"]
    assert "extra_content" not in sent["api.groq.com"]


def test_without_keys_explains():
    target = router(lambda request: httpx.Response(500), keys=())
    with pytest.raises(LLMError, match="налаштуваннях"):
        asyncio.run(collect(target))


def test_fit_shrinks_tools_first_and_keeps_question():
    messages = [{"role": "system", "content": "s" * 100}, {"role": "user", "content": "старе" * 100},
                {"role": "assistant", "content": "давнє"}, {"role": "user", "content": "нове"},
                {"role": "assistant", "content": None, "tool_calls": []},
                {"role": "tool", "tool_call_id": "a", "content": "x" * 5000}]
    small = fit(messages, 1500)
    assert sum(len(item["content"] or "") for item in small) <= 1500
    assert small[0]["role"] == "system" and any(item["content"] == "нове" for item in small)


def test_anthropic_conversion():
    system, messages = convert([
        {"role": "system", "content": "S"}, {"role": "user", "content": "?"},
        {"role": "assistant", "content": None, "tool_calls": [ToolCall("a", "x", '{"q":1}').message()]},
        {"role": "tool", "tool_call_id": "a", "content": "r"}, {"role": "user", "content": "далі"}])
    assert system == "S"
    assert [item["role"] for item in messages] == ["user", "assistant", "user"]
    assert messages[1]["content"][0]["input"] == {"q": 1}
    assert [block["type"] for block in messages[2]["content"]] == ["tool_result", "text"]


def test_overloaded_server_is_retried():
    answers = [httpx.Response(503), httpx.Response(200, text=sse(delta(content="Є")))]
    assert asyncio.run(collect(router(lambda request: answers.pop(0), keys=("gemini",)))) == [Text("Є")]


def test_long_limit_fails_fast():
    started = time.monotonic()
    with pytest.raises(LLMError) as caught:
        asyncio.run(collect(router(lambda request: httpx.Response(429, headers={"retry-after": "600"}))))
    assert caught.value.kind == "limit" and time.monotonic() - started < 1


def test_claude_request_keeps_tools_when_they_are_not_allowed():
    from raven.llm.anthropic import Anthropic

    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, text='data: {"type":"content_block_delta","index":0,"delta":'
                                        '{"type":"text_delta","text":"Так"}}\n\ndata: {"type":"message_stop"}\n\n')

    async def scenario():
        target = Anthropic("m", "k", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        return [event async for event in target.stream([{"role": "user", "content": "?"}],
                                                       Bench().registry.schemas(), allow_tools=False)]

    assert asyncio.run(scenario()) == [Text("Так")]
    assert seen["tool_choice"] == {"type": "none"} and seen["tools"][0]["input_schema"]["type"] == "object"


def test_hung_handshake_is_retried():
    """CI 23.12.2026: сервер погоди приймав TCP, але не завершував перше TLS-рукостискання."""
    from raven.llm.base import http_client

    async def scenario():
        attempts = 0

        async def serve(reader, writer):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                await asyncio.sleep(1)  # мовчимо довше за межу
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with http_client(timeout=httpx.Timeout(5, connect=0.2)) as client:
            with pytest.raises(httpx.TransportError):
                await client.get(f"https://127.0.0.1:{port}/")
        server.close()
        return attempts

    assert asyncio.run(scenario()) >= 2


def test_single_stall_does_not_banish_the_main_model(monkeypatch):
    """Жива розмова 29.12.2026: після разової затримки Gemini ще сім реплік ішли до слабшої моделі."""
    from raven.llm import router as module

    seen, now = [], [1000.0]
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    broken = [True]

    def handler(request):
        seen.append("gemini" if "google" in request.url.host else "groq")
        bad = seen[-1] == "gemini" and broken[0]
        return httpx.Response(503) if bad else httpx.Response(200, text=sse(delta(content="Так")))

    async def scenario():
        target = router(handler)
        await collect(target)  # збій, відповідає запасна
        await collect(target)  # той самий хід: основну не чіпаємо
        now[0] += 10
        await collect(target)  # наступна репліка: пробуємо знову, другий збій поспіль
        now[0] += 10
        await collect(target)  # тепер довша пауза
        broken[0] = False
        now[0] += 40
        await collect(target)

    asyncio.run(scenario())
    assert seen == ["gemini", "groq", "groq", "gemini", "groq", "groq", "gemini"]


def test_small_model_gets_a_reminder_at_the_end():
    bodies = {}

    def handler(request):
        bodies[request.url.host] = json.loads(request.content)["messages"]
        return httpx.Response(503) if "google" in request.url.host else httpx.Response(200, text=sse(delta(content="ок")))

    asyncio.run(collect(router(handler)))
    assert "на «ти»" in bodies["api.groq.com"][-1]["content"]
    assert bodies["generativelanguage.googleapis.com"][-1]["role"] == "user"


def test_silently_cut_stream_is_an_error():
    """Gemini 29.12.2026: 1 з 6 потоків закінчувався без finish_reason і [DONE]."""
    body = "".join(f"data: {json.dumps(delta(content=part))}\n\n" for part in ("Готове тісто. ", "Воно заоща"))

    async def scenario():
        parts = []
        with pytest.raises(LLMError) as caught:
            async for event in router(lambda request: httpx.Response(200, text=body)).stream(
                    [{"role": "user", "content": "?"}], []):
                parts.append(event.value)
        return parts, caught.value.kind

    assert asyncio.run(scenario()) == (["Готове тісто. ", "Воно заоща"], "cut")
