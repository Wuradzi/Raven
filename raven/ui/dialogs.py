"""Майстер першого запуску та налаштування."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from raven import __version__, paths
from raven.importer import import_from
from raven.settings import VOICES
from raven.speech import audio
from raven.system import autostart
from raven.ui.style import logo_pixmap
from raven.ui.widgets import ModelDownloader, label

KEY_PAGES = {"gemini": "https://aistudio.google.com/apikey", "groq": "https://console.groq.com/keys",
             "openai": "https://platform.openai.com/api-keys", "anthropic": "https://console.anthropic.com/settings/keys"}
TITLES = {"gemini": "Gemini", "groq": "Groq", "openai": "OpenAI", "anthropic": "Claude", "ollama": "Ollama"}


class KeyField(QWidget):
    """Поле ключа з перевіркою. Збережений ключ не показується, лише факт його наявності."""

    _checked = Signal(str, str)

    def __init__(self, service, provider: str):
        super().__init__()
        self._service, self.provider = service, provider
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.edit.setAccessibleName(f"Ключ {TITLES[provider]}")
        self._refresh()
        get = QPushButton("Отримати")
        get.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(KEY_PAGES[provider])))
        self._check = QPushButton("Зберегти")
        self._check.clicked.connect(self.check)
        self._remove = QPushButton("Видалити")
        self._remove.clicked.connect(self._delete)
        self._status = label("", "small")
        row = QHBoxLayout()
        for widget in (self.edit, get, self._check, self._remove):
            row.addWidget(widget, int(widget is self.edit))
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(3)
        column.addLayout(row)
        column.addWidget(self._status)
        self._remove.setVisible(self.saved)
        self._checked.connect(self._done)

    @property
    def saved(self) -> bool:
        return bool(self._service.secrets.get(self.provider))

    def _refresh(self) -> None:
        self.edit.setPlaceholderText("Ключ збережено" if self.saved else "Встав ключ")

    def check(self) -> None:
        value = self.edit.text().strip()
        if not value:
            self._status.setText("Встав ключ у поле.")
            return
        self._check.setEnabled(False)
        self._status.setText("Перевіряю…")
        future = self._service.submit(self._service.check_key(self.provider, value))
        future.add_done_callback(lambda item: self._checked.emit(value, item.exception() and "Не вдалося перевірити."
                                                                 or item.result()))

    def _done(self, value: str, error: str) -> None:
        self._check.setEnabled(True)
        if error:
            self._status.setText(error + " Ключ не збережено.")
            return
        self._service.secrets.set(self.provider, value)
        self._service.router.reset()
        self._service.recognizer.cloud.reset()
        self.edit.clear()
        self._refresh()
        self._remove.show()
        self._status.setText(f"Працює. Ключ збережено: {self._service.secrets.location}.")

    def _delete(self) -> None:
        self._service.secrets.set(self.provider, "")
        self._refresh()
        self._remove.setVisible(self.saved)
        self._status.setText("Ключ видалено з Raven.")


def device_box(kind: str, current: str) -> QComboBox:
    box = QComboBox()
    box.addItem("Системний", "")
    try:
        for name in audio.devices(kind):
            box.addItem(name, name)
    except Exception:  # без звукової підсистеми PortAudio кидає власні винятки
        box.setEnabled(False)
    box.setCurrentIndex(max(0, box.findData(current)))
    return box


class MicrophoneTest(QWidget):
    """Живий рівень сигналу: одразу видно, чи Raven чує."""

    def __init__(self, device):
        super().__init__()
        self._device, self._microphone, self._peak, self._started = device, None, 0.0, 0.0
        self._button = QPushButton("Перевірити мікрофон")
        self._button.clicked.connect(self.toggle)
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._status = label("Скажи кілька слів, і смужка має рухатися.", "small")
        self._timer = QTimer(self, interval=60)
        self._timer.timeout.connect(self._poll)
        row = QHBoxLayout()
        row.addWidget(self._button)
        row.addWidget(self._bar, 1)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addLayout(row)
        column.addWidget(self._status)

    def toggle(self) -> None:
        if self._microphone:
            self.stop()
            return
        self._microphone = audio.Microphone(self._device())
        try:
            self._microphone.start()
        except Exception:
            self._microphone = None
            self._status.setText("Не вдалося відкрити мікрофон. Перевір, чи його під'єднано й чи дозволено доступ.")
            return
        self._peak, self._started = 0.0, time.monotonic()
        self._button.setText("Зупинити")
        self._timer.start()

    def _poll(self) -> None:
        level = 0.0
        while self._microphone and not self._microphone.blocks.empty():
            level = max(level, float(abs(self._microphone.blocks.get_nowait()).max()))
        self._peak = max(self._peak, level)
        self._bar.setValue(min(100, round(level ** 0.5 * 110)))
        if self._peak > 0.05:
            self._status.setText("Чую тебе.")
        elif time.monotonic() - self._started > 5:
            self._status.setText("Звуку немає. Перевір дозвіл на мікрофон у параметрах системи або вибери інший."
                                 if self._peak == 0 else "Дуже тихо. Говори ближче або вибери інший мікрофон.")

    def stop(self) -> None:
        self._timer.stop()
        self._bar.setValue(0)
        self._button.setText("Перевірити мікрофон")
        if self._microphone:
            self._microphone.stop()
            self._microphone = None


class Importer(QPushButton):
    def __init__(self, service, on_done=lambda: None):
        super().__init__("Перенести з Raven 0.1…")
        self._service, self._on_done = service, on_done
        self.clicked.connect(self._choose)

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Вибери теку старого Raven", str(Path.home()))
        if folder:
            QMessageBox.information(self, "Raven", import_from(Path(folder), self._service.secrets, self._service.memory))
            self._service.router.reset()
            self._on_done()


class Wizard(QDialog):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        self._service = service
        settings = service.settings
        self.setWindowTitle("Знайомство з Raven")
        self.setMinimumSize(620, 520)
        self._pages = QStackedWidget()

        self._name, self._city = QLineEdit(settings.user_name), QLineEdit(settings.city)
        self._city.setPlaceholderText("Для погоди, наприклад Луцьк")
        logo = label()
        logo.setPixmap(logo_pixmap(150))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        form = QFormLayout()
        form.addRow("Як до тебе звертатися", self._name)
        form.addRow("Твоє місто", self._city)
        self._page("Привіт, я Рейвен", "Голосовий асистент, який розуміє українську, відкриває програми, шукає в інтернеті, "
                   "нагадує й пам'ятає те, що ти попросиш.", logo, form, Importer(service, self._keys_changed))

        self._gemini, self._groq = KeyField(service, "gemini"), KeyField(service, "groq")
        self._page("Мовна модель", "Потрібен хоча б один ключ. Обидва сервіси мають безкоштовний рівень. Текст розмови "
                   "надсилається вибраному сервісу; ключі лежать у сховищі паролів системи.",
                   label("Gemini — розум асистента, рекомендовано", "muted"), self._gemini,
                   label("Groq — точніше розпізнавання голосу й запасна модель, за бажанням", "muted"), self._groq)

        self._downloader = ModelDownloader(lambda: service.settings)
        self._downloader.finished.connect(service.warm_up)
        self._page("Голос і слух", "Ці моделі працюють прямо на комп'ютері. Слово «Рейвен» вони шукають без інтернету, "
                   "тож фрази без нього нікуди не надсилаються.", self._downloader,
                   label("Завантаження можна зупинити й продовжити пізніше. Без моделей працює текстове спілкування.",
                         "small"))

        self._microphone = MicrophoneTest(lambda: service.settings.input_device)
        self._page("Мікрофон", "Система може запитати дозвіл. Без нього Raven відповідатиме лише на текст.",
                   self._microphone,
                   label("Спробуй сказати:\n«Рейвен, котра година?»\n«Рейвен, яка завтра погода?»\n"
                         "«Рейвен, нагадай за десять хвилин вимкнути чайник»\n«Рейвен, стоп» — перервати відповідь",
                         "muted"))

        self._back, self._next = QPushButton("Назад"), QPushButton("Далі")
        self._next.setObjectName("primary")
        self._next.setDefault(True)
        self._back.clicked.connect(lambda: self._go(-1))
        self._next.clicked.connect(lambda: self._go(1))
        buttons = QHBoxLayout()
        buttons.addWidget(self._back)
        buttons.addStretch(1)
        buttons.addWidget(self._next)
        column = QVBoxLayout(self)
        column.setContentsMargins(32, 28, 32, 22)
        column.addWidget(self._pages, 1)
        column.addLayout(buttons)
        self._go(0)

    def _page(self, title: str, text: str, *items) -> None:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        column.addWidget(label(title, "heading"))
        column.addWidget(label(text, "muted"))
        for item in items:
            column.addWidget(item) if isinstance(item, QWidget) else column.addLayout(item)
        column.addStretch(1)
        self._pages.addWidget(page)

    def _keys_changed(self) -> None:
        for field in (self._gemini, self._groq):
            field._refresh()

    def _go(self, step: int) -> None:
        index = self._pages.currentIndex() + step
        settings = self._service.settings
        settings.user_name, settings.city = self._name.text().strip(), self._city.text().strip()
        self._microphone.stop()
        if index >= self._pages.count():
            self.accept()
            return
        self._pages.setCurrentIndex(index)
        self._back.setVisible(index > 0)
        self._next.setText("Почати" if index == self._pages.count() - 1 else "Далі")

    def done(self, result: int) -> None:
        self._microphone.stop()
        self._downloader.stop()
        self._service.settings.setup_done = True
        self._service.apply_settings()
        super().done(result)


class SettingsDialog(QDialog):
    history_cleared = Signal()
    _models = Signal(str, list, str)
    _version = Signal(str)

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self._service = service
        self.setWindowTitle("Налаштування Raven")
        self.setMinimumSize(560, 480)
        self.resize(700, 640)
        tabs = QTabWidget()
        for title, build in (("Загальні", self._general), ("Модель", self._model), ("Голос", self._voice),
                             ("Приватність", self._privacy), ("Про програму", self._about)):
            page = QWidget(objectName="chat")
            form = QFormLayout(page)
            form.setContentsMargins(6, 18, 14, 6)
            form.setVerticalSpacing(12)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            build(form)
            scroll = QScrollArea(widgetResizable=True)  # на малих екранах вкладка прокручується, а не стискається
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            tabs.addTab(scroll, title)
        box = QDialogButtonBox()
        save = box.addButton("Зберегти", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setObjectName("primary")
        box.addButton("Скасувати", QDialogButtonBox.ButtonRole.RejectRole)
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        column = QVBoxLayout(self)
        column.addWidget(tabs)
        column.addWidget(box)

    @staticmethod
    def _choice(options: dict, current) -> QComboBox:
        box = QComboBox()
        for key, title in options.items():
            box.addItem(title, key)
        box.setCurrentIndex(max(0, box.findData(current)))
        return box

    @staticmethod
    def _check(title: str, value: bool) -> QCheckBox:
        box = QCheckBox(title)
        box.setChecked(value)
        return box

    def _general(self, form: QFormLayout) -> None:
        settings = self._service.settings
        self._name, self._city = QLineEdit(settings.user_name), QLineEdit(settings.city)
        self._tray = self._check("Закрите вікно лишає Raven працювати в треї", settings.close_to_tray)
        self._start = self._check("Слухати одразу після запуску", settings.listen_on_start)
        form.addRow("Ім'я", self._name)
        form.addRow("Місто", self._city)
        form.addRow(self._start)
        form.addRow(self._tray)
        self._autostart = self._check("Запускати разом із системою", autostart.enabled())
        self._autostart.setEnabled(autostart.available())
        form.addRow(self._autostart)
        if not autostart.available():
            form.addRow(label("Автозапуск доступний у встановленій програмі.", "small"))
        programs = QPushButton("Відкрити теку програм")
        programs.clicked.connect(self._open_programs)
        form.addRow(programs)
        form.addRow(Importer(self._service))

    def _open_programs(self) -> None:
        folder = self._service.programs.folder
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _model(self, form: QFormLayout) -> None:
        settings = self._service.settings
        self._provider = self._choice(TITLES, settings.llm_order[0])
        form.addRow("Основна", self._provider)
        self._llm = {}
        for provider, title in TITLES.items():
            box = QComboBox()
            box.setEditable(True)
            box.setCurrentText(settings.llm_models.get(provider, ""))
            box.lineEdit().setPlaceholderText("Назва моделі")
            self._llm[provider] = box
            refresh = QPushButton("Список")
            refresh.setToolTip("Отримати доступні моделі від сервісу")
            refresh.clicked.connect(lambda _=False, name=provider: self._load_models(name))
            row = QHBoxLayout()
            row.addWidget(box, 1)
            row.addWidget(refresh)
            form.addRow(title, row)
            if provider in KEY_PAGES:
                form.addRow("", KeyField(self._service, provider))
        self._ollama = QLineEdit(settings.ollama_url)
        form.addRow("Адреса Ollama", self._ollama)
        self._model_status = label("Якщо основна модель недоступна, Raven переходить до наступної з ключем.", "small")
        form.addRow(self._model_status)
        self._models.connect(self._show_models)

    def _load_models(self, provider: str) -> None:
        async def load():
            return await self._service.router.provider(provider).models()

        def done(future) -> None:
            error = future.exception()
            self._models.emit(provider, [] if error else future.result(), str(error) if error else "")

        self._model_status.setText("Отримую список…")
        self._service.submit(load()).add_done_callback(done)

    def _show_models(self, provider: str, names: list, error: str) -> None:
        self._model_status.setText(error or f"{TITLES[provider]}: моделей — {len(names)}.")
        if names:
            box = self._llm[provider]
            current = box.currentText()
            box.clear()
            box.addItems(names)
            box.setCurrentText(current)

    def _voice(self, form: QFormLayout) -> None:
        settings = self._service.settings
        self._stt = self._choice({"auto": "Точніше: Whisper у хмарі Groq, резерв локально",
                                  "local": "Приватніше: лише на цьому комп'ютері",
                                  "cloud": "Лише хмара, локально — коли вона недоступна"}, settings.stt_engine)
        self._stt_model = self._choice({"parakeet": "Parakeet v3 — точна, до 1,2 ГБ пам'яті",
                                        "moonshine": "Moonshine — легка, до 0,5 ГБ, лише некомерційно"}, settings.stt_model)
        self._wake = self._check("Відповідати лише на звертання «Рейвен»", settings.wake_word_required)
        self._followup = QSpinBox(minimum=0, maximum=120, value=settings.followup_seconds, suffix=" с")
        self._silence = QSpinBox(minimum=300, maximum=3000, singleStep=100, value=settings.end_silence_ms, suffix=" мс")
        self._input, self._output = (device_box("input", settings.input_device),
                                     device_box("output", settings.output_device))
        self._speak = self._check("Озвучувати відповіді", settings.speak)
        self._speaker = self._choice(VOICES, settings.voice)
        self._speed = QSlider(Qt.Orientation.Horizontal, minimum=50, maximum=200, value=round(settings.speech_speed * 100))
        self._volume = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=100, value=round(settings.volume * 100))
        listen = QPushButton("Прослухати")
        listen.clicked.connect(self._preview)
        self._downloader = ModelDownloader(lambda: self._service.settings)
        self._downloader.finished.connect(self._service.warm_up)
        self._microphone = MicrophoneTest(self._input.currentData)
        for title, widget in (("Розпізнавання", self._stt), ("Локальна модель", self._stt_model), ("", self._wake),
                              ("Чекати продовження", self._followup), ("Пауза в кінці фрази", self._silence),
                              ("Мікрофон", self._input), ("", self._microphone), ("Динаміки", self._output),
                              ("", self._speak), ("Голос", self._speaker), ("Темп", self._speed),
                              ("Гучність голосу", self._volume), ("", listen), ("Моделі", self._downloader)):
            form.addRow(title, widget)

    def _preview(self) -> None:
        voice, name = self._service.speaker.voice, self._speaker.currentData()
        speed, volume = self._speed.value() / 100, self._volume.value() / 100
        if not voice.ready:
            self._downloader._status.setText("Спершу завантаж моделі.")
            return

        def play() -> None:
            samples, rate = voice.synthesize("Привіт! Так звучить мій голос.", name, speed)
            self._service.player.play(samples * volume, rate)

        threading.Thread(target=play, daemon=True).start()

    def _privacy(self, form: QFormLayout) -> None:
        settings = self._service.settings
        self._share = self._check("Передавати постійну пам'ять мовній моделі", settings.share_memory)
        self._days = QSpinBox(minimum=0, maximum=3650, value=settings.keep_history_days, suffix=" днів")
        self._days.setSpecialValueText("завжди")
        folder = QPushButton("Відкрити теку пам'яті й документів")
        folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.knowledge_dir()))))
        clear = QPushButton("Стерти історію розмов…")
        clear.clicked.connect(self._clear)
        form.addRow(label("Слово «Рейвен» шукає лише локальна модель. У хмару йдуть тільки звернення до Raven: текст — "
                          "мовній моделі, а звук — у Groq, якщо вибрано хмарне розпізнавання. Зверненням "
                          "вважаються й репліки без імені: одразу після голосової відповіді, під час запитання "
                          "«так чи ні» та коли вимкнено слово активації. Записи звуку не "
                          "зберігаються, журнал не містить тексту розмов.", "muted"))
        form.addRow(self._share)
        form.addRow("Зберігати історію", self._days)
        form.addRow(folder)
        form.addRow(clear)

    def _clear(self) -> None:
        answer = QMessageBox.question(self, "Raven", "Стерти всю історію розмов? Повернути її не вийде. "
                                      "Пам'ять і нагадування залишаться.")
        if answer == QMessageBox.StandardButton.Yes:
            self._service.store.clear_history()
            self.history_cleared.emit()

    def _about(self, form: QFormLayout) -> None:
        settings = self._service.settings
        self._updates = self._check("Повідомляти про нові версії", settings.check_updates)
        check = QPushButton("Перевірити оновлення")
        status = label("", "muted")
        status.setOpenExternalLinks(True)
        logs = QPushButton("Відкрити теку журналів")
        logs.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(paths.logs_dir()))))

        def show(tag: str) -> None:
            status.setText(f"Є новіша версія: <a href='https://github.com/Wuradzi/Raven/releases/latest'>{tag}</a>"
                           if tag else "Новіших версій не знайдено.")

        self._version.connect(show)
        check.clicked.connect(lambda: self._service.submit(self._service.newer_version()).add_done_callback(
            lambda future: self._version.emit("" if future.exception() else future.result())))
        form.addRow(label(f"Raven {__version__}", "heading"))
        form.addRow(label("Українськомовний голосовий асистент. Код — ліцензія MIT. Моделі: Parakeet v3 (NVIDIA, "
                          "CC-BY-4.0), Silero VAD (MIT), голоси Piper на даних ukrainian_tts (CC0). "
                          "Рушій мовлення — sherpa-onnx, інтерфейс — Qt (LGPL).", "muted"))
        form.addRow(self._updates)
        form.addRow(check, status)
        form.addRow(logs)

    def _save(self) -> None:
        settings = self._service.settings
        settings.user_name, settings.city = self._name.text().strip(), self._city.text().strip()
        settings.close_to_tray, settings.listen_on_start = self._tray.isChecked(), self._start.isChecked()
        first = self._provider.currentData()
        settings.llm_order = [first, *(name for name in settings.llm_order if name != first)]
        settings.llm_models = {name: box.currentText().strip() for name, box in self._llm.items()}
        settings.ollama_url = self._ollama.text().strip() or "http://localhost:11434"
        settings.stt_engine, settings.stt_model = self._stt.currentData(), self._stt_model.currentData()
        settings.wake_word_required, settings.followup_seconds = self._wake.isChecked(), self._followup.value()
        settings.end_silence_ms = self._silence.value()
        settings.input_device, settings.output_device = self._input.currentData(), self._output.currentData()
        settings.speak, settings.voice = self._speak.isChecked(), self._speaker.currentData()
        settings.speech_speed, settings.volume = self._speed.value() / 100, self._volume.value() / 100
        settings.share_memory, settings.keep_history_days = self._share.isChecked(), self._days.value()
        settings.check_updates = self._updates.isChecked()
        if autostart.available() and self._autostart.isChecked() != autostart.enabled():
            try:
                autostart.set_enabled(self._autostart.isChecked())
            except OSError:
                QMessageBox.warning(self, "Raven", "Система не дозволила змінити автозапуск.")
        self.accept()

    def done(self, result: int) -> None:
        self._microphone.stop()
        self._downloader.stop()
        super().done(result)
