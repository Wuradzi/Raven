"""Спільні елементи: індикатор, репліка, завантаження моделей."""

from __future__ import annotations

import html
import math
import re
import threading

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QAbstractButton,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from raven.speech.models import DownloadError, download, needed
from raven.ui.style import LINK, LOGO_RATIO, STATE_COLORS, TILE, paint_glow, paint_logo


class Orb(QAbstractButton):
    """Кнопка-індикатор: колір і пульс показують, що зараз робить Raven."""

    def __init__(self, size: int = 72):
        super().__init__()
        self._size, self._state, self._phase = size, "off", 0.0
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._timer = QTimer(self, interval=40)
        self._timer.timeout.connect(self._tick)

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    def set_state(self, state: str) -> None:
        self._state = state
        if state in ("hearing", "thinking", "speaking"):
            self._timer.start()
        else:
            self._timer.stop()  # у спокої не витрачаємо батарею на анімацію
        self.update()

    def _tick(self) -> None:
        self._phase += 0.18
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pulse = (math.sin(self._phase) + 1) / 2 if self._timer.isActive() else 0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(TILE))
        painter.drawEllipse(QRectF(0, 0, self._size, self._size))
        inset = 5
        side = self._size - 2 * inset
        clip = QPainterPath()
        clip.addEllipse(QRectF(0, 0, self._size, self._size))
        painter.setClipPath(clip)
        # Кільце логотипа збігається з кільцем стану, тому малюнок трохи вищий за кнопку.
        ring = paint_logo(painter, QRectF(inset, inset, side, side * LOGO_RATIO), fill_width=True)
        strength = {"off": 0.15, "waiting": 0.35, "attentive": 0.6}.get(self._state, 0.45 + 0.5 * pulse)
        paint_glow(painter, ring, QColor(STATE_COLORS[self._state]), strength)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QColor("#ffffff"))
            painter.drawEllipse(QRectF(1, 1, self._size - 2, self._size - 2))


def label(text: str = "", name: str = "", wrap: bool = True) -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def to_html(text: str) -> str:
    """Безпечний показ: чужі теги екрануються, оформлюються лише блоки коду."""
    parts = re.split(r"```[^\n`]*\n?(.*?)(?:```|$)", text, flags=re.DOTALL)
    result = []
    for index, part in enumerate(parts):
        safe = html.escape(part.strip("\n"))
        if index % 2:
            result.append(f"<pre style='font-family: Menlo, Consolas, monospace; white-space: pre-wrap'>{safe}</pre>")
        elif safe.strip():
            result.append(safe.replace("\n", "<br>"))
    return "".join(result)


class Bubble(QWidget):
    def __init__(self, kind: str, text: str = ""):
        super().__init__()
        self.text = text
        self._body = label("", kind)
        self._body.setTextFormat(Qt.TextFormat.RichText)
        self._body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                           | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self._body.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self._sources = label("", "small")
        self._sources.setOpenExternalLinks(True)
        self._sources.setTextFormat(Qt.TextFormat.RichText)
        self._sources.hide()
        column = QVBoxLayout()
        column.setSpacing(4)
        column.addWidget(self._body)
        column.addWidget(self._sources)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        if kind == "user":
            row.addStretch(1)
        row.addLayout(column, 5)
        if kind != "user":
            row.addStretch(1)
        self.set_text(text)

    def set_text(self, text: str) -> None:
        self.text = text
        self._body.setText(to_html(text) or "…")

    def append(self, part: str) -> None:
        self.set_text(self.text + part)

    def set_sources(self, sources: list[tuple[str, str]]) -> None:
        links = [f"<a style='color:{LINK}' href='{html.escape(url, quote=True)}'>{html.escape(title[:70] or url[:70])}</a>"
                 for title, url in sources if url.startswith(("https://", "http://"))]
        self._sources.setText("Джерела: " + " · ".join(links))
        self._sources.setVisible(bool(links))


class ModelDownloader(QWidget):
    """Завантажує відсутні моделі у фоновому потоці."""

    finished = Signal()
    _progress = Signal(str, float)
    _ended = Signal(str)

    def __init__(self, settings):
        super().__init__()
        self._settings, self._cancel, self._thread = settings, threading.Event(), None
        self._status = label("", "muted")
        self._bar = QProgressBar()
        self._bar.setRange(0, 1000)
        self._button = QPushButton("Завантажити")
        self._button.clicked.connect(self.toggle)
        row = QHBoxLayout()
        row.addWidget(self._bar, 1)
        row.addWidget(self._button)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self._status)
        column.addLayout(row)
        self._progress.connect(self._show)
        self._ended.connect(self._end)
        self.refresh()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def refresh(self) -> None:
        missing = needed(self._settings())
        total = sum(model.size for model in missing) // 1_000_000
        self._status.setText(f"Потрібно завантажити {total} МБ: " + ", ".join(model.title for model in missing) + "."
                             if missing else "Усі моделі мовлення на місці.")
        self._bar.setValue(0 if missing else 1000)
        self._button.setVisible(bool(missing))

    def toggle(self) -> None:
        if self.running:
            self._cancel.set()
            return
        self._cancel.clear()
        self._button.setText("Зупинити")
        self._thread = threading.Thread(target=self._work, args=(needed(self._settings()),), daemon=True)
        self._thread.start()

    def _work(self, missing) -> None:
        total, before = sum(model.size for model in missing), 0
        try:
            for model in missing:
                download(model, lambda done, _, title=model.title, base=before:
                         self._progress.emit(title, (base + done) / total), self._cancel)
                before += model.size
            self._ended.emit("")
        except DownloadError as error:
            self._ended.emit(str(error))
        except OSError:
            self._ended.emit("Не вдалося записати файл. Перевір місце на диску.")

    def _show(self, title: str, share: float) -> None:
        self._bar.setValue(round(share * 1000))
        self._status.setText(f"{title}: разом {share * 100:.0f}%" + (". Розпаковую…" if share >= 1 else ""))

    def _end(self, error: str) -> None:
        self._button.setText("Продовжити" if error else "Завантажити")
        self.refresh()
        if error:
            self._status.setText(error)
        else:
            self.finished.emit()

    def stop(self) -> None:
        self._cancel.set()
