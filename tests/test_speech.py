"""Голосовий тракт без мікрофона, моделей і мережі."""

import threading
import time

import httpx
import numpy as np
import pytest

from raven.settings import Secrets, Settings
from raven.speech import models
from raven.speech.audio import BLOCK, resample
from raven.speech.barge import OverlapDetector
from raven.speech.listener import Listener, Segmenter
from raven.speech.normalize import for_speech
from raven.speech.stt import CloudSTT, Recognizer, Transcript
from raven.speech.tts import Speaker


@pytest.mark.parametrize(("text", "spoken"), [
    ("Зараз 09:05.", "Зараз дев'ята година п'ять хвилин."),
    ("Нагадаю завтра о 18:30: чай.", "Нагадаю завтра о вісімнадцятій годині тридцять хвилин: чай."),
    ("Сьогодні середа, 23 грудня.", "Сьогодні середа, двадцять третє грудня."),
    ("Від -3 до 1 °C, вітер 3 м/с", "Від мінус три до один градус, вітер три метри на секунду"),
    ("1200 гривень і 2 хвилини", "тисяча двісті гривень і дві хвилини"),
    ("0501", "нуль п'ять нуль один"), ("3,5 км", "три кома п'ять кілометра"),
    ("Відкрив Google Chrome.", "Відкрив гугл хром."), ("**Так** [1]", "Так"),
    ("у 2026 році", "у дві тисячі двадцять шостому році"),
    ("```x=1```", "Код показав на екрані."), ("🙂", "")])
def test_for_speech(text, spoken):
    assert for_speech(text) == spoken


def blocks(pattern):
    return [np.full(BLOCK, 0.5 if mark == "#" else 0.0, np.float32) for mark in pattern]


def segments(pattern, silence_ms=320):
    segmenter = Segmenter(silence_ms, detect=lambda block: block[0] > 0)
    return [found for block in blocks(pattern) if (found := segmenter.feed(block))]


def test_segmenter_joins_pauses_and_keeps_preroll():
    found = segments("." * 20 + "#" * 8 + "." * 5 + "#" * 8 + "." * 12)
    assert len(found) == 1
    assert len(found[0][0]) // BLOCK == 14 + 7 + 5 + 8 + 10
    assert found[0][1] is False


def test_segmenter_ignores_clicks_and_cuts_endless_noise():
    assert segments("..##" + "." * 20) == []
    assert segments("#" * 1000)[0][1] is True


def test_resample_keeps_duration():
    assert len(resample(np.zeros(48000, np.float32), 48000, 16000)) == 16000


class Ear:
    def __init__(self, heard="", refined=None):
        self.heard, self.refined, self.cloud_calls = heard, refined, 0
        self.local = self

    def hear(self, samples):
        return self.heard

    def refine(self, samples, heard):
        self.cloud_calls += 1
        return Transcript(self.refined or heard, "local")


class SilentPlayer:
    paused = False

    def level(self):
        return 0.0


class Mouth:
    speaking, current, recent, player = False, "", [], SilentPlayer()


@pytest.fixture
def listening():
    settings = Settings()
    log = {"text": [], "state": [], "stop": 0}

    def stop():
        log["stop"] += 1

    ear, mouth = Ear(), Mouth()
    listener = Listener(lambda: settings, ear, mouth, lambda text, cut: log["text"].append(text),
                        log["state"].append, stop, print)

    def say(text, overlapped=False):
        ear.heard = text
        listener._phrase(np.zeros(16000, np.float32), False, overlapped)

    return listener, ear, mouth, log, say, settings


def test_other_people_are_ignored_and_not_sent_anywhere(listening):
    listener, ear, _, log, say, _ = listening
    say("Мамо, купи хліба")
    assert log["text"] == [] and ear.cloud_calls == 0


def test_wake_then_follow_up(listening):
    listener, ear, _, log, say, _ = listening
    say("Рейван котра година.")
    say("А завтра?")  # вікно відкриває служба після відповіді
    listener.open_window()
    say("А завтра?")
    assert log["text"] == ["котра година", "А завтра?"]


def test_name_alone_opens_window(listening):
    _, _, _, log, say, _ = listening
    say("Рейвен!")
    say("Відкрий пошту")
    assert log["text"] == ["Відкрий пошту"] and "called" in log["state"]


def test_yes_without_name_while_waiting(listening):
    listener, _, _, log, say, _ = listening
    listener.waiting_answer = True
    say("Так")
    assert log["text"] == ["Так"]


def test_own_voice_is_not_a_command(listening):
    _, _, mouth, log, say, _ = listening
    mouth.recent = ["Я Рейвен, твій голосовий асистент."]
    say("Рейвен твій голосовий асистент", overlapped=True)
    say("просто розмова", overlapped=True)
    assert log["text"] == [] and log["stop"] == 0


def test_stop_inside_own_speech(listening):
    """Акустична перевірка 23.12.2026: «стоп» зливався з мовою Raven в одну довгу фразу."""
    listener, ear, mouth, log, _, _ = listening
    segmenter = Segmenter(320, detect=lambda block: True)
    mouth.speaking, mouth.current = True, "Вона складається з багатьох нейронів"
    ear.heard = "складається з багатьох"
    for block in blocks("#" * 40):
        listener._step(segmenter, block)
    assert log["stop"] == 0
    ear.heard = "багатьох Рейвен стоп"
    for block in blocks("#" * 20):
        listener._step(segmenter, block)
    assert log["stop"] == 1 and listener.attentive


def test_overlap_detector_ignores_own_echo_and_notices_a_person():
    detector, random = OverlapDetector(), np.random.default_rng(1)
    voice = [0.02 + 0.08 * abs(random.normal()) for _ in range(400)]

    def echo(index, person=0.0):
        played = max(voice[max(0, index - 15):index + 1])
        return detector.feed(np.full(BLOCK, 0.3 * voice[index] + person, np.float32), played)

    assert not any(echo(index) for index in range(300))
    assert any(echo(index, person=0.08) for index in range(300, 312))


def test_interruption(listening):
    _, _, mouth, log, say, _ = listening
    mouth.recent = ["Довга відповідь про погоду."]
    say("Стоп", overlapped=True)
    say("Рейвен, відкрий пошту", overlapped=True)
    assert log["stop"] == 2 and log["text"] == ["відкрий пошту"]


# --- хмарне розпізнавання ---
def cloud(handler):
    secrets = Secrets()
    secrets._cache["groq"] = "k"
    return CloudSTT(secrets, httpx.Client(transport=httpx.MockTransport(handler)))


def test_cloud_limit_switches_model_then_local():
    """23.12.2026 Raven 0.1 замовк, коли вичерпався добовий ліміт однієї моделі."""
    seen = []

    def handler(request):
        seen.append("turbo" if b"large-v3-turbo" in request.content else "large")
        return httpx.Response(429, headers={"retry-after": "900"}) if seen[-1] == "large" else \
            httpx.Response(200, json={"text": "Відкрий пошту"})

    engine = cloud(handler)
    samples = np.zeros(1600, np.float32)
    assert engine.transcribe(samples) == engine.transcribe(samples) == "Відкрий пошту"
    assert seen == ["large", "turbo", "turbo"]


@pytest.mark.parametrize("handler", [lambda request: httpx.Response(429), lambda request: httpx.Response(200, json={
    "text": "Дякую за перегляд!"})])
def test_recognizer_falls_back_to_local(handler):
    settings = Settings()
    recognizer = Recognizer(lambda: settings, None, local=type("L", (), {"model": "parakeet", "ready": True})(),
                            cloud=cloud(handler))
    assert recognizer.refine(np.zeros(1600, np.float32), "Відкрий пошту") == Transcript("Відкрий пошту", "local")


# --- озвучення ---
class SlowPlayer:
    def __init__(self):
        self.played, self._halt = [], threading.Event()

    def play(self, samples, rate, wanted=lambda: True):
        self._halt.clear()
        self.played.append(len(samples))
        self._halt.wait(0.3)

    def stop(self):
        self._halt.set()


class FakeVoice:
    ready = True

    def synthesize(self, text, voice, speed):
        return np.zeros(len(text), np.float32), 100


def wait(condition, seconds=3):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def test_stop_silences_queue_and_next_reply_works():
    player, states = SlowPlayer(), []
    speaker = Speaker(lambda: Settings(), None, player, states.append, FakeVoice())
    for text in ("один", "два слова", "три довгих слова"):
        speaker.say(text)
    wait(lambda: player.played)
    speaker.stop()
    wait(lambda: not speaker.speaking)
    assert player.played == [4]
    speaker.say("знову")
    wait(lambda: len(player.played) == 2 and not speaker.speaking)
    assert states == [True, False, True, False]


# --- завантаження моделей ---
def fake_model(*contents):
    import hashlib

    sources = tuple(models.Source(f"https://x/{number}.onnx", len(content), hashlib.sha256(content).hexdigest())
                    for number, content in enumerate(contents))
    return models.Model("m", "М", "fake", tuple(source.name for source in sources), sources)


def fetch(model, handler, progress=lambda done, total: None):
    models.download(model, progress, threading.Event(), httpx.Client(transport=httpx.MockTransport(handler)))


def test_download_resumes_and_verifies():
    first, second = bytes(range(256)) * 4000, b"tokens"
    model, seen = fake_model(first, second), []
    parts = models.paths.models_dir() / ".fake.parts"
    parts.mkdir()
    (parts / "0.onnx").write_bytes(first[:1000])

    def handler(request):
        if request.url.path == "/1.onnx":
            return httpx.Response(200, content=second)
        assert request.headers["range"] == "bytes=1000-"
        return httpx.Response(206, content=first[1000:])

    fetch(model, handler, lambda done, total: seen.append((done, total)))
    assert model.ready() and not parts.exists()
    assert seen[-1] == (model.size, model.size) and seen == sorted(seen)


def test_corrupted_download_is_rejected():
    model = fake_model(b"good content")
    with pytest.raises(models.DownloadError, match="пошкоджено"):
        fetch(model, lambda request: httpx.Response(200, content=b"evil content"))
    assert not model.ready()


def test_file_replaced_by_a_shorter_one_is_explained(monkeypatch):
    """25.12.2026: автор замінив архів Parakeet, і завантаження падало з «помилкою 416»."""
    monkeypatch.setattr(threading.Event, "wait", lambda self, timeout=None: True)
    model = fake_model(b"0123456789")

    def handler(request):
        return httpx.Response(416) if "range" in request.headers else httpx.Response(200, content=b"01234567")

    with pytest.raises(models.DownloadError, match="змінено на сервері"):
        fetch(model, handler)


@pytest.mark.parametrize(("local", "cloud", "said"), [
    ("Так", "Ні", []), ("Ні", "Так", []), ("Мі.", "Так.", []), ("Так", "Так, але спочатку збережи", []),
    ("Так", "Так.", ["Так"]), ("то", "Так.", ["Так"]), ("Ні", "Ні", ["Ні"]), ("Яка погода", "Яка погода?", ["Яка погода?"])])
def test_permission_needs_both_recognizers(listening, local, cloud, said):
    """29.12.2026 хмара записала «Так» як «Ні»; навпаки було б дозволом на дію."""
    listener, ear, _, log, _, _ = listening
    listener.waiting_answer = True
    ear.heard = local
    ear.refine = lambda samples, heard: Transcript(cloud, "cloud")
    listener._phrase(np.zeros(16000, np.float32), False, False)
    assert log["text"] == said
    assert ("unclear" in log["state"]) is (not said)
