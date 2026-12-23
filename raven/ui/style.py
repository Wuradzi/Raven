"""Кольори, стилі та малюнок-логотип."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPalette, QPixmap

INK, PANEL, RAISED, LINE = "#14161b", "#1b1e25", "#262a33", "#343a46"
TEXT, MUTED, ACCENT, WARM, DANGER = "#eceef2", "#a0a8b6", "#8fb4ff", "#f2b56b", "#f08a80"
STATE_COLORS = {"off": "#5b6270", "waiting": "#6d7687", "attentive": ACCENT, "hearing": "#7ce0b8", "thinking": WARM,
                "speaking": "#c3a6ff"}

SHEET = f"""
* {{ font-size: 14px; color: {TEXT}; }}
QMainWindow, QDialog, QScrollArea, #chat {{ background: {INK}; border: none; }}
#header, #composer {{ background: {PANEL}; }}
#title {{ font-size: 17px; font-weight: 600; }}
#heading {{ font-size: 22px; font-weight: 600; }}
#muted {{ color: {MUTED}; }}
#small {{ color: {MUTED}; font-size: 12px; }}
#user {{ background: #2c3a57; border-radius: 14px; padding: 10px 14px; }}
#assistant {{ background: {RAISED}; border-radius: 14px; padding: 10px 14px; }}
#error {{ background: #40282a; border-radius: 14px; padding: 10px 14px; }}
#confirm {{ background: #3a3122; border-radius: 12px; }}
#banner {{ background: #2a3040; border-radius: 12px; }}
QPushButton {{ background: {RAISED}; border: 1px solid {LINE}; border-radius: 9px; padding: 7px 14px; }}
QPushButton:hover {{ background: #303642; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #69707e; }}
QPushButton#primary {{ background: {ACCENT}; color: #10131a; border: none; font-weight: 600; }}
QPushButton#primary:hover {{ background: #a8c4ff; }}
QPushButton#primary:disabled {{ background: {LINE}; color: #8b93a1; }}
QLineEdit, QComboBox, QSpinBox {{ background: {INK}; border: 1px solid {LINE}; border-radius: 9px; padding: 7px 10px;
    selection-background-color: #3b5488; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL}; selection-background-color: #3b5488; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ padding: 8px 14px; color: {MUTED}; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-color: {ACCENT}; }}
QProgressBar {{ background: {RAISED}; border: none; border-radius: 5px; height: 10px; text-align: center; font-size: 1px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QSlider::groove:horizontal {{ background: {LINE}; height: 4px; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 16px; margin: -6px 0; border-radius: 8px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; height: 0; }}
QToolTip {{ background: {RAISED}; border: 1px solid {LINE}; padding: 4px; }}
"""


def palette() -> QPalette:
    """Темна палітра для частин, які Fusion малює сам: прапорці, стрілки, меню."""
    value = QPalette()
    for role, color in ((QPalette.ColorRole.Window, INK), (QPalette.ColorRole.Base, RAISED),
                        (QPalette.ColorRole.Button, RAISED), (QPalette.ColorRole.Text, TEXT),
                        (QPalette.ColorRole.WindowText, TEXT), (QPalette.ColorRole.ButtonText, TEXT),
                        (QPalette.ColorRole.PlaceholderText, "#858d9b"), (QPalette.ColorRole.Highlight, "#3b5488"),
                        (QPalette.ColorRole.HighlightedText, TEXT), (QPalette.ColorRole.Link, ACCENT)):
        value.setColor(role, QColor(color))
    return value


def paint_raven(painter: QPainter, area: QRectF, color: QColor) -> None:
    """Силует голови крука: дзьоб, чоло, око."""
    painter.save()
    painter.translate(area.topLeft())
    painter.scale(area.width() / 100, area.height() / 100)
    path = QPainterPath(QPointF(6, 50))
    path.cubicTo(QPointF(22, 38), QPointF(30, 36), QPointF(38, 32))
    path.cubicTo(QPointF(48, 12), QPointF(78, 14), QPointF(88, 38))
    path.cubicTo(QPointF(95, 56), QPointF(90, 74), QPointF(94, 92))
    path.lineTo(QPointF(44, 92))
    path.cubicTo(QPointF(48, 78), QPointF(44, 66), QPointF(36, 58))
    path.cubicTo(QPointF(26, 56), QPointF(16, 54), QPointF(6, 50))
    eye = QPainterPath()
    eye.addEllipse(QPointF(58, 38), 5, 5)
    painter.fillPath(path.subtracted(eye), color)
    painter.restore()


def app_pixmap(size: int = 256, badge: str = "") -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    # Поля, як у значків macOS; на інших системах вони не заважають.
    margin = size * 0.09
    square = QPainterPath()
    square.addRoundedRect(QRectF(margin, margin, size - 2 * margin, size - 2 * margin), size * 0.19, size * 0.19)
    painter.fillPath(square, QColor("#1d2230"))
    paint_raven(painter, QRectF(size * 0.21, size * 0.2, size * 0.58, size * 0.58), QColor(ACCENT))
    if badge:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(badge))
        painter.drawEllipse(QRectF(size * 0.64, size * 0.64, size * 0.28, size * 0.28))
    painter.end()
    return pixmap


def app_icon(badge: str = "") -> QIcon:
    icon = QIcon()
    for size in (16, 32, 64, 128, 256, 512):
        icon.addPixmap(app_pixmap(size, badge))
    return icon
