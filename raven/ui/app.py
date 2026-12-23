"""Запуск інтерфейсу: один екземпляр, трей, міст між потоками служби та Qt."""

from __future__ import annotations

import logging
import os
import sys

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from raven import APP_NAME, __version__, paths
from raven.assistant import Event
from raven.service import Service
from raven.ui.dialogs import SettingsDialog, Wizard
from raven.ui.style import SHEET, STATE_COLORS, app_icon, palette
from raven.ui.window import MainWindow


class Bridge(QObject):
    """Події приходять із потоків служби, а віджети можна чіпати лише в головному."""

    event = Signal(object)
    version = Signal(str)


class QtApplication(QApplication):
    """Cmd+Q і вимкнення системи мають справді закривати програму, а не ховати вікно в трей."""

    leaving = Signal()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Quit:
            self.leaving.emit()
        return super().event(event)


def _channel() -> str:
    import hashlib

    return "raven-" + hashlib.sha256(str(paths.data_dir()).encode()).hexdigest()[:16]


def _already_running() -> bool:
    socket = QLocalSocket()
    socket.connectToServer(_channel())
    if not socket.waitForConnected(400):
        return False
    socket.write(b"show")
    socket.waitForBytesWritten(400)
    return True


class Application:
    def __init__(self, qt: QtApplication, hidden: bool = False):
        self.qt = qt
        self.bridge = Bridge()
        self.service = Service(self.bridge.event.emit)
        tray = QSystemTrayIcon.isSystemTrayAvailable()
        self.window = MainWindow(self.service, can_hide=tray)
        self.bridge.event.connect(self._event, Qt.ConnectionType.QueuedConnection)
        self.bridge.version.connect(self._newer)
        self.window.settings_requested.connect(self.open_settings)
        self.window.hidden_to_tray.connect(self._explain_tray)
        self._explained = False
        self.tray = self._tray() if tray else None
        self.server = QLocalServer()
        QLocalServer.removeServer(_channel())
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.listen(_channel())
        self.server.newConnection.connect(self.show)
        qt.leaving.connect(self._leave)
        qt.commitDataRequest.connect(self._leave)
        qt.aboutToQuit.connect(self._hide)
        qt.setQuitOnLastWindowClosed(not tray)
        if not (hidden and tray and self.service.settings.setup_done):
            self.show()
        if not self.service.settings.setup_done:
            Wizard(self.service, self.window).exec()
        self._begin()

    def _begin(self) -> None:
        settings = self.service.settings
        self.window.refresh()
        self.service.warm_up()
        from raven.speech.models import needed

        if settings.listen_on_start and not needed(settings):
            self.window.set_listening(True)
        if settings.check_updates:
            self.service.submit(self.service.newer_version()).add_done_callback(
                lambda future: None if future.exception() else self.bridge.version.emit(future.result()))

    def _tray(self) -> QSystemTrayIcon:
        self._menu = QMenu()
        show = QAction("Показати Raven", self._menu, triggered=self.show)
        self._listen = QAction("Слухати", self._menu, checkable=True)
        self._listen.triggered.connect(self.window.set_listening)
        settings = QAction("Налаштування…", self._menu, triggered=self.open_settings)
        leave = QAction("Вийти", self._menu, triggered=self.quit)
        self._menu.addActions([show, self._listen, settings, leave])
        tray = QSystemTrayIcon(app_icon(), self.qt)
        tray.setContextMenu(self._menu)
        tray.setToolTip("Raven")
        if sys.platform != "darwin":  # на macOS клік завжди відкриває меню
            tray.activated.connect(lambda reason: reason == QSystemTrayIcon.ActivationReason.Trigger and self.show())
        tray.show()
        return tray

    def _event(self, event: Event) -> None:
        self.window.on_event(event)
        if not self.tray:
            return
        if event.kind == "mic":
            listening = event.text != "off"
            self._listen.setChecked(listening)
            self.tray.setIcon(app_icon(STATE_COLORS["attentive"] if listening else ""))
        elif event.kind == "reminder" or (event.kind == "error" and not self.window.isActiveWindow()):
            self.tray.showMessage("Raven", event.text, app_icon(), 15000)

    def _newer(self, tag: str) -> None:
        if tag:
            self._event(Event("reminder", f"Вийшла нова версія Raven, {tag}. Завантажити можна зі сторінки релізів."))

    def _explain_tray(self) -> None:
        if self.tray and not self._explained:
            self._explained = True
            self.tray.showMessage("Raven", "Я працюю далі. Вийти можна через значок у треї.", app_icon(), 6000)

    def show(self) -> None:
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.service, self.window)
        dialog.history_cleared.connect(self.window.load_history)
        if dialog.exec():
            self.service.apply_settings()
        self.service.warm_up()
        self.window.refresh()

    def _hide(self) -> None:
        self.window.hide()
        if self.tray:
            self.tray.hide()

    def _leave(self, *_) -> None:
        self.window.quitting = True

    def quit(self) -> None:
        self._leave()
        self.window.close()
        self.qt.quit()


def create_qt() -> QApplication:
    qt = QApplication.instance() or QtApplication(sys.argv[:1])
    qt.setApplicationName(APP_NAME)
    qt.setApplicationVersion(__version__)
    qt.setDesktopFileName("raven")
    qt.setStyle("Fusion")
    qt.setPalette(palette())
    qt.setStyleSheet(SHEET)
    qt.setWindowIcon(app_icon())
    return qt


def run(hidden: bool = False) -> int:
    qt = create_qt()
    if _already_running():
        return 0
    try:
        application = Application(qt, hidden)
    except OSError as error:
        QMessageBox.critical(None, "Raven", f"Не вдалося запустити Raven: {error}")
        return 1
    code = qt.exec()
    application.service.close()
    logging.shutdown()
    # Рідні потоки моделей і звуку можуть ще працювати; звичайне завершення Python чекало б на них або падало.
    os._exit(code)
