"""Інтерфейс у режимі без екрана: події, підтвердження, майстер, налаштування."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from raven.assistant import Event  # noqa: E402
from raven.service import Service  # noqa: E402
from raven.ui.app import create_qt  # noqa: E402
from raven.ui.dialogs import SettingsDialog, Wizard  # noqa: E402
from raven.ui.widgets import to_html  # noqa: E402
from raven.ui.window import MainWindow  # noqa: E402


@pytest.fixture
def service():
    create_qt()
    value = Service(lambda event: None, audio=False)
    yield value
    value.close()


def test_conversation_flow(service):
    window = MainWindow(service)
    for event in (Event("user", "Закрий Safari"), Event("state", "thinking"), Event("status", "Виконую"),
                  Event("delta", "Закрити "), Event("delta", "Safari?"), Event("confirm", "Закрити Safari?"),
                  Event("reply", "Закрити Safari?"), Event("state", "idle")):
        window.on_event(event)
    assert not window._confirm.isHidden() and window._question.text() == "Закрити Safari?"
    assert window._messages.count() == 4  # розтягування, підказка, дві репліки
    window.on_event(Event("confirm_closed"))
    assert window._confirm.isHidden()


def test_banner_explains_missing_key(service):
    service.settings.llm_models["ollama"] = ""
    window = MainWindow(service)
    assert "ключ" in window._banner_text.text() and not window._banner.isHidden()


def test_foreign_markup_is_escaped():
    assert "<img" not in to_html("<img src=x>\n```\n<b>\n```")


def test_settings_round_trip(service):
    dialog = SettingsDialog(service)
    dialog._name.setText("Влад")
    dialog._provider.setCurrentIndex(dialog._provider.findData("groq"))
    dialog._speaker.setCurrentIndex(dialog._speaker.findData("lada"))
    dialog._save()
    assert (service.settings.user_name, service.settings.llm_order[0], service.settings.voice) == ("Влад", "groq", "lada")


def test_wizard_reaches_the_end(service):
    wizard = Wizard(service)
    wizard._city.setText("Луцьк")
    for _ in range(4):
        wizard._next.click()
    assert service.settings.setup_done and service.settings.city == "Луцьк"


def test_import_from_old_version(service, tmp_path):
    from raven.importer import import_from

    old = tmp_path / "old"
    (old / "data" / "knowledge").mkdir(parents=True)
    (old / ".env").write_text("GEMINI_API_KEY='abc'\nGROQ_API_KEY=\n", encoding="utf-8")
    (old / "data" / "knowledge" / "info.txt").write_text("Мене звати Влад\n", encoding="utf-8")
    (old / "data" / "knowledge" / "план.md").write_text("x", encoding="utf-8")
    assert import_from(old, service.secrets, service.memory) == "Перенесено: ключів — 1, фактів — 1, документів — 1."
    assert service.secrets.get("gemini") == "abc" and service.memory.files() == ["план.md"]
    assert "Нового" in import_from(old, service.secrets, service.memory)


def test_system_quit_closes_window_that_normally_hides(service):
    """Cmd+Q лише ховав вікно, і програма не давала себе закрити."""
    from PySide6.QtCore import QEvent

    qt, window = create_qt(), MainWindow(service, can_hide=True)
    window.show()
    window.close()
    assert not window.quitting
    qt.leaving.connect(lambda: setattr(window, "quitting", True))
    qt.event(QEvent(QEvent.Type.Quit))
    assert window.quitting and window.close()


def test_logo_is_packaged_and_drawn():
    from raven.ui.style import LOGO, app_pixmap

    create_qt()
    assert LOGO.is_file()
    image = app_pixmap(256).toImage()
    colors = {image.pixelColor(x, y).name() for x in range(60, 200, 3) for y in range(60, 200, 3)}
    assert len(colors) > 50  # крук, а не порожня плитка
