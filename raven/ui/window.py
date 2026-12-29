"""Головне вікно: розмова, індикатор стану, підтвердження."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from raven.assistant import Event
from raven.speech.models import needed
from raven.ui.widgets import Bubble, Orb, label

STATUS = {"off": "Мікрофон вимкнено", "waiting": "Скажи «Рейвен»", "attentive": "Слухаю", "hearing": "Чую тебе",
          "thinking": "Думаю", "speaking": "Говорю"}


class MainWindow(QMainWindow):
    settings_requested = Signal()
    hidden_to_tray = Signal()

    def __init__(self, service, can_hide: bool = True):
        super().__init__()
        self._service, self._can_hide = service, can_hide
        self._mic, self._thinking, self._speaking, self._note = "off", False, False, ""
        self._reply: Bubble | None = None
        self.quitting = False
        self.setWindowTitle("Raven")
        self.resize(560, 720)
        self.setMinimumSize(400, 480)
        root = QWidget()
        column = QVBoxLayout(root)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self._header())
        column.addWidget(self._chat(), 1)
        self._confirm = self._confirm_bar()
        self._banner = self._banner_bar()
        for bar in (self._banner, self._confirm):
            holder = QVBoxLayout()
            holder.setContentsMargins(16, 0, 16, 8)
            holder.addWidget(bar)
            column.addLayout(holder)
            bar.hide()
        column.addWidget(self._composer())
        self.setCentralWidget(root)
        QShortcut(QKeySequence.StandardKey.New, self, activated=service.new_conversation)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), self, activated=service.interrupt)
        self.load_history()
        self.refresh()

    def _header(self) -> QWidget:
        header = QWidget(objectName="header")
        new = QPushButton("Нова розмова")
        new.clicked.connect(self._service.new_conversation)
        settings = QPushButton("Налаштування")
        settings.clicked.connect(self.settings_requested)
        row = QHBoxLayout(header)
        row.setContentsMargins(18, 12, 12, 12)
        row.addWidget(label("Raven", "title", wrap=False))
        row.addStretch(1)
        row.addWidget(new)
        row.addWidget(settings)
        return header

    def _chat(self) -> QWidget:
        inner = QWidget(objectName="chat")
        self._messages = QVBoxLayout(inner)
        self._messages.setContentsMargins(16, 16, 16, 16)
        self._messages.setSpacing(10)
        self._messages.addStretch(1)
        self._empty = label("Напиши або скажи, що потрібно.\n\n«Рейвен, відкрий калькулятор»\n"
                            "«Рейвен, які новини про космос?»\n«Рейвен, нагадай о шостій зателефонувати»", "muted")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._messages.addWidget(self._empty)
        self._scroll = QScrollArea(widgetResizable=True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(inner)
        self._stick = True
        bar = self._scroll.verticalScrollBar()
        # Не смикаємо прокрутку, якщо людина читає вище.
        bar.valueChanged.connect(lambda value: setattr(self, "_stick", value >= bar.maximum() - 40))
        bar.rangeChanged.connect(lambda _, top: self._stick and bar.setValue(top))
        return self._scroll

    def _confirm_bar(self) -> QWidget:
        bar = QFrame(objectName="confirm")
        self._question = label()
        yes, no = QPushButton("Так", objectName="primary"), QPushButton("Ні")
        yes.clicked.connect(lambda: self._service.ask("Так"))
        no.clicked.connect(lambda: self._service.ask("Ні"))
        row = QHBoxLayout(bar)
        row.addWidget(self._question, 1)
        row.addWidget(no)
        row.addWidget(yes)
        return bar

    def _banner_bar(self) -> QWidget:
        bar = QFrame(objectName="banner")
        self._banner_text = label()
        button = QPushButton("Налаштувати")
        button.clicked.connect(self.settings_requested)
        row = QHBoxLayout(bar)
        row.addWidget(self._banner_text, 1)
        row.addWidget(button)
        return bar

    def _composer(self) -> QWidget:
        composer = QWidget(objectName="composer")
        self._orb = Orb()
        self._orb.setAccessibleName("Говорити з Raven")
        self._orb.setToolTip("Говорити без слова «Рейвен»")
        self._orb.clicked.connect(self._talk)
        self._status = label("", "small", wrap=False)
        self._listen = QPushButton("Вимкнути мікрофон")
        self._listen.setFlat(True)
        self._listen.clicked.connect(lambda: self.set_listening(self._mic == "off"))
        self._stop = QPushButton("Стоп")
        self._stop.clicked.connect(self._service.interrupt)
        self._input = QLineEdit(placeholderText="Повідомлення")
        self._input.setMaxLength(8000)
        self._input.returnPressed.connect(self._send)
        send = QPushButton("Надіслати", objectName="primary")
        send.clicked.connect(self._send)
        top = QHBoxLayout()
        top.addWidget(self._status, 1)
        top.addWidget(self._stop)
        top.addWidget(self._listen)
        bottom = QHBoxLayout()
        bottom.addWidget(self._input, 1)
        bottom.addWidget(send)
        column = QVBoxLayout()
        column.addLayout(top)
        column.addLayout(bottom)
        row = QHBoxLayout(composer)
        row.setContentsMargins(14, 10, 14, 14)
        row.setSpacing(12)
        row.addWidget(self._orb)
        row.addLayout(column, 1)
        return composer

    # --- дії ---
    def _send(self) -> None:
        text = self._input.text().strip()
        if text:
            self._input.clear()
            self._stick = True
            self._service.ask(text)

    def _talk(self) -> None:
        settings = self._service.settings
        cloud = settings.stt_engine != "local" and self._service.secrets.get("groq")
        if any(model.key == "vad" for model in needed(settings)) or not (self._service.recognizer.local.ready or cloud):
            self.settings_requested.emit()
            return
        self._service.talk_now()

    def set_listening(self, enabled: bool) -> None:
        if enabled and any(model.key in ("vad", self._service.settings.stt_model)
                           for model in needed(self._service.settings)):
            self.settings_requested.emit()
            return
        self._service.set_listening(enabled)
        self._mic = "waiting" if enabled else "off"
        self.refresh()

    def _add(self, kind: str, text: str) -> Bubble:
        self._empty.hide()
        bubble = Bubble(kind, text)
        self._messages.addWidget(bubble)
        return bubble

    def load_history(self) -> None:
        while self._messages.count() > 2:
            self._messages.takeAt(2).widget().deleteLater()
        self._reply = None
        self._empty.show()
        for message in self._service.store.messages(60):
            self._add("user" if message["role"] == "user" else "assistant", message["content"])

    # --- події служби (у потоці інтерфейсу) ---
    def on_event(self, event: Event) -> None:
        handler = getattr(self, f"_on_{event.kind}", None)
        if handler:
            handler(event)
            self.refresh()

    def _on_user(self, event: Event) -> None:
        self._reply, self._note = None, ""
        self._stick = True
        self._add("user", event.text)

    def _on_delta(self, event: Event) -> None:
        self._note = ""
        if self._reply is None:
            self._reply = self._add("assistant", "")
        self._reply.append(event.text)

    def _on_display(self, event: Event) -> None:
        self._add("assistant", event.text)
        self._reply = None  # подальший текст — окремою реплікою під кодом

    def _on_status(self, event: Event) -> None:
        self._note = event.text

    def _on_sources(self, event: Event) -> None:
        if self._reply is None:
            self._reply = self._add("assistant", "")
        self._reply.set_sources(event.data)

    def _on_reply(self, event: Event) -> None:
        data = event.data or {}
        if event.text and self._reply is None:
            self._add("error" if data.get("error") else "assistant", event.text)
        elif event.text and self._reply is not None:
            self._reply.set_text(event.text)
        self._reply = None

    def _on_reminder(self, event: Event) -> None:
        self._add("assistant", event.text)

    def _on_error(self, event: Event) -> None:
        self._add("error", event.text)

    def _on_confirm(self, event: Event) -> None:
        self._question.setText(event.text)
        self._confirm.show()

    def _on_confirm_closed(self, event: Event) -> None:
        self._confirm.hide()

    def _on_conversation(self, event: Event) -> None:
        self.load_history()

    def _on_state(self, event: Event) -> None:
        self._thinking = event.text == "thinking"
        if not self._thinking:
            self._note = ""

    def _on_speaking(self, event: Event) -> None:
        self._speaking = bool(event.data)

    def _on_mic(self, event: Event) -> None:
        self._mic = {"called": "attentive", "unclear": "attentive"}.get(event.text, event.text)

    def refresh(self) -> None:
        state = "speaking" if self._speaking else "thinking" if self._thinking else self._mic
        self._orb.set_state(state)
        self._status.setText(self._note + "…" if self._note and self._thinking else STATUS[state])
        self._stop.setVisible(self._speaking or self._thinking)
        self._listen.setText("Увімкнути мікрофон" if self._mic == "off" else "Вимкнути мікрофон")
        if not self._service.router.available():
            self._banner_text.setText("Додай ключ мовної моделі, щоб почати розмову.")
        elif needed(self._service.settings):
            self._banner_text.setText("Для голосу потрібно завантажити моделі мовлення.")
        else:
            self._banner.hide()
            return
        self._banner.show()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._input.setFocus)

    def closeEvent(self, event) -> None:
        if self.quitting or not (self._can_hide and self._service.settings.close_to_tray):
            self.quitting = True
            event.accept()
            return
        event.ignore()
        self.hide()
        self.hidden_to_tray.emit()
