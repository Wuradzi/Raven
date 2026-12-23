"""Кольори, стилі та логотип. Гама й малюнок крука — з Raven 0.1."""

from __future__ import annotations

from functools import cache
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer

LOGO = Path(__file__).parent.parent / "resources" / "raven.svg"
INK, PANEL, RAISED, LINE = "#0b0b15", "#13131f", "#292436", "#785997"
TEXT, MUTED, ACCENT, LINK = "#e5dff4", "#bdb4d2", "#bd7fff", "#c9a7ff"
FIELD, SELECTION, TILE, RING = "#282238", "#643e8f", "#13131f", "#7450a5"
LOGO_RATIO = 1.09  # висота малюнка до ширини кільця: хвіст пір'я виходить за коло
STATE_COLORS = {"off": "#51465f", "waiting": RING, "attentive": ACCENT, "hearing": "#f0dcff", "thinking": "#d4b073",
                "speaking": "#a041eb"}
VIOLET = "qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #a65bea,stop:1 #6532bb)"
CARD = "qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #242433,stop:0.6 #13131f,stop:1 #1b1929)"

SHEET = f"""
* {{ font-size: 14px; color: {TEXT}; }}
QMainWindow, QScrollArea, #chat {{ background: {INK}; border: none; }}
QDialog, QMessageBox {{ background: {PANEL}; }}
QDialog #chat, QDialog QScrollArea {{ background: {PANEL}; }}
#header, #composer {{ background: {CARD}; }}
#title {{ font-size: 17px; font-weight: 600; color: #f6f1ff; }}
#heading {{ font-size: 22px; font-weight: 600; color: #f6f1ff; }}
#muted {{ color: {MUTED}; }}
#small {{ color: {MUTED}; font-size: 12px; }}
#user {{ background: #292037; border: 1px solid #4d3b66; border-radius: 15px; padding: 10px 14px; }}
#assistant {{ background: #171326; border-radius: 15px; padding: 10px 14px; }}
#error {{ background: #3a2030; border-radius: 15px; padding: 10px 14px; }}
#confirm {{ background: #33263a; border: 1px solid #d4b073; border-radius: 12px; }}
#banner {{ background: #242030; border: 1px solid #695485; border-radius: 12px; }}
QPushButton {{ background: {RAISED}; border: 1px solid {LINE}; border-radius: 10px; padding: 7px 14px; }}
QPushButton:hover {{ background: #3b2b51; border-color: {ACCENT}; }}
QPushButton:focus {{ border-color: #d5b4ff; }}
QPushButton:disabled {{ color: #766b86; background: #211d2a; border-color: #41354f; }}
QPushButton#primary {{ background: {VIOLET}; color: #ffffff; border: 1px solid transparent; font-weight: 600; }}
QPushButton#primary:hover, QPushButton#primary:focus {{ border-color: #e5c7ff; }}
QPushButton#primary:disabled {{ background: #40304f; color: #8f82a3; }}
QLineEdit, QComboBox, QSpinBox {{ background: {FIELD}; border: 1px solid {LINE}; border-radius: 10px; padding: 7px 10px;
    selection-background-color: {SELECTION}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: #d5b4ff; }}
QComboBox QAbstractItemView {{ background: #242030; selection-background-color: {SELECTION}; }}
QMenu {{ background: #242030; border: 1px solid {LINE}; }}
QMenu::item:selected {{ background: {SELECTION}; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ padding: 8px 14px; color: {MUTED}; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: #f6f1ff; border-color: {ACCENT}; }}
QProgressBar {{ background: {RAISED}; border: none; border-radius: 5px; height: 10px; text-align: center; font-size: 1px; }}
QProgressBar::chunk {{ background: {VIOLET}; border-radius: 5px; }}
QSlider::groove:horizontal {{ background: #4d3b66; height: 4px; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 16px; margin: -6px 0; border-radius: 8px; }}
QScrollBar:vertical {{ background: transparent; width: 9px; }}
QScrollBar::handle:vertical {{ background: #70508e; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QToolTip {{ background: #242030; border: 1px solid {LINE}; padding: 4px; }}
"""


def palette() -> QPalette:
    """Темна палітра для частин, які Fusion малює сам: прапорці, стрілки, меню."""
    value = QPalette()
    for role, color in ((QPalette.ColorRole.Window, INK), (QPalette.ColorRole.Base, RAISED),
                        (QPalette.ColorRole.Button, RAISED), (QPalette.ColorRole.Text, TEXT),
                        (QPalette.ColorRole.WindowText, TEXT), (QPalette.ColorRole.ButtonText, TEXT),
                        (QPalette.ColorRole.PlaceholderText, "#9488a8"), (QPalette.ColorRole.Highlight, SELECTION),
                        (QPalette.ColorRole.HighlightedText, TEXT), (QPalette.ColorRole.Link, LINK)):
        value.setColor(role, QColor(color))
    return value


@cache
def _renderer() -> QSvgRenderer:
    return QSvgRenderer(str(LOGO))


@cache
def _artwork() -> QImage:
    """Логотип, обрізаний до видимої частини: полотно SVG вище за сам малюнок, і крук стояв би не по центру."""
    view = _renderer().viewBoxF()
    ring = _renderer().boundsOnElement("raven-ring").adjusted(-3, -3, 3, 3)
    bounds = QRectF(ring.left(), ring.top(), ring.width(), max(ring.height(), 416 - ring.top()))
    scale = 1024 / bounds.height()
    image = QImage(round(bounds.width() * scale), 1024, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    _renderer().render(painter, QRectF(-bounds.left() * scale, -bounds.top() * scale,
                                       view.width() * scale, view.height() * scale))
    painter.end()
    return image


def paint_logo(painter: QPainter, area: QRectF, fill_width: bool = False) -> QRectF:
    """Малює логотип по центру `area` зі збереженням пропорцій; повертає місце кільця."""
    image = _artwork()
    height = area.width() * image.height() / image.width() if fill_width else min(area.width(), area.height())
    width = height * image.width() / image.height()
    target = QRectF(area.center().x() - width / 2, area.center().y() - height / 2, width, height)
    # Поступове зменшення: одразу з 1024 до 16 точок дрібні деталі рвуться.
    pixels = max(1, round(height * painter.device().devicePixelRatioF()))
    small = image.scaledToHeight(pixels, Qt.TransformationMode.SmoothTransformation)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawImage(target, small)
    return QRectF(target.left(), target.top(), width, width)


def logo_pixmap(size: int) -> QPixmap:
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    paint_logo(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def app_pixmap(size: int = 256, badge: str = "") -> QPixmap:
    """Значок програми: та сама темна плитка й пропорції, що у Raven 0.1."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    margin = size * (0.1 if size >= 64 else 0.02)  # у треї поля лише зменшують малюнок
    side = size - 2 * margin
    tile = QPainterPath()
    tile.addRoundedRect(QRectF(margin, margin, side, side), side * 0.225, side * 0.225)
    painter.fillPath(tile, QColor(TILE))
    painter.setClipPath(tile)
    art = side * (0.72 if size >= 64 else 1.3)  # дрібний значок показує самого крука, без кільця
    paint_logo(painter, QRectF((size - art) / 2, (size - art) / 2, art, art))
    painter.setClipping(False)
    if badge:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(badge))
        painter.drawEllipse(QRectF(size * 0.66, size * 0.66, size * 0.3, size * 0.3))
    painter.end()
    return pixmap


def app_icon(badge: str = "") -> QIcon:
    icon = QIcon()
    for size in (16, 32, 64, 128, 256, 512):
        icon.addPixmap(app_pixmap(size, badge))
    return icon


def paint_glow(painter: QPainter, ring: QRectF, color: QColor, strength: float) -> None:
    """Сяйво навколо кільця, як у старому вікні, коли Raven говорив."""
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for inset in range(5, 0, -1):
        glow = QColor(color)
        glow.setAlphaF(strength * (6 - inset) / 6)
        painter.setPen(QPen(glow, 2))
        painter.drawEllipse(ring.adjusted(-inset / 2, -inset / 2, inset / 2, inset / 2))
