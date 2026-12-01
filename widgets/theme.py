"""QuickReply 浅色主题，包含 Qt 控件、列表绘制和 Windows 对话框标题栏。"""
import ctypes
import sys

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QDialog

SEARCH_HINT = '搜索全部分组的话术或标签'

CANVAS = '#f5f8fa'
SURFACE = '#ffffff'
TINT = '#e8f1f7'
SELECTED = '#d5e8f5'
HOVER = '#eef5f9'
BORDER = '#c9d7e1'
FOCUS = '#5785a3'
INK = '#233847'
MUTED = '#516978'
ACCENT = '#285b79'
DISABLED = '#70818d'

STYLE = f"""
    QWidget {{ font-family: 'Microsoft YaHei UI'; }}
    QMainWindow, QDialog, QuickSelectPopup, FloatingSearchWidget {{ background: {CANVAS}; }}
    CustomTitleBar {{ background: {TINT}; border-bottom: 1px solid {BORDER}; }}
    CustomTitleBar QLabel {{ color: {INK}; }}
    CustomTitleBar QPushButton, QuickSelectPopup QPushButton {{
        background: transparent; color: {ACCENT}; border: 1px solid transparent; padding: 0;
    }}
    CustomTitleBar QPushButton:hover, QuickSelectPopup QPushButton:hover {{ background: {SELECTED}; }}
    QLabel#emptyState, QLabel#helperText {{ color: {MUTED}; }}
    QGroupBox {{
        background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 6px;
        margin-top: 10px; padding: 9px 8px 6px; font-weight: bold; color: {ACCENT};
    }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; }}
    QPushButton {{
        background: {SURFACE}; color: {INK}; border: 1px solid {BORDER};
        border-radius: 4px; padding: 4px 8px;
    }}
    QPushButton:hover {{ background: {HOVER}; }}
    QPushButton#primaryButton:enabled, QPushButton:default:enabled {{
        background: {TINT}; color: {ACCENT}; border-color: {FOCUS};
    }}
    QPushButton:pressed, QPushButton:checked, QPushButton#primaryButton:enabled:hover,
    QPushButton:default:enabled:hover {{ background: {SELECTED}; }}
    QPushButton:disabled {{ background: {CANVAS}; color: {DISABLED}; border-color: {BORDER}; }}
    QLineEdit, QTextEdit, QListWidget, QComboBox, QAbstractSpinBox {{
        background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 4px;
        selection-background-color: {SELECTED}; selection-color: {INK};
    }}
    QLineEdit, QComboBox, QAbstractSpinBox {{ padding: 4px 7px; }}
    QPushButton:focus, CustomTitleBar QPushButton:focus, QLineEdit:focus,
    QComboBox:focus, QListWidget:focus, QTextEdit:focus, QAbstractSpinBox:focus {{
        border-color: {FOCUS};
    }}
    QListWidget::item {{ padding: 4px 7px; border-radius: 3px; }}
    QListWidget::item:hover:!selected, QMenu::item:hover {{ background: {HOVER}; color: {INK}; }}
    QListWidget::item:selected, QListWidget::item:selected:hover,
    QMenu::item:selected {{ background: {SELECTED}; color: {INK}; }}
    QMenu, QToolTip {{ background: {SURFACE}; color: {INK}; border: 1px solid {BORDER}; padding: 3px; }}
    QMenu::item {{ padding: 5px 18px; }}
    QSplitter::handle {{ background: {BORDER}; width: 2px; }}
"""


class _DialogCaptionFilter(QObject):
    """Windows 原生标题栏不参与 Qt 样式表绘制。"""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, QDialog) and obj.isWindow():
            hwnd = ctypes.c_void_p(int(obj.winId()))
            for attribute, color in ((35, TINT), (36, INK)):  # DWMWA_CAPTION_COLOR / TEXT_COLOR
                rgb = QColor(color)
                value = ctypes.c_uint32(rgb.red() | rgb.green() << 8 | rgb.blue() << 16)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
                )
        return False


def apply_light_theme(app):
    app.setStyle('Fusion')
    palette = app.style().standardPalette()
    role = QPalette.ColorRole
    for key, color in (
        (role.Window, CANVAS), (role.Base, SURFACE), (role.AlternateBase, HOVER),
        (role.WindowText, INK), (role.Text, INK), (role.Button, SURFACE),
        (role.ButtonText, INK), (role.Highlight, SELECTED), (role.HighlightedText, INK),
        (role.PlaceholderText, MUTED), (role.ToolTipBase, SURFACE), (role.ToolTipText, INK),
        (role.Link, ACCENT), (role.Accent, FOCUS),
    ):
        palette.setColor(key, QColor(color))
    for key in (role.ButtonText, role.WindowText, role.Text):
        palette.setColor(QPalette.ColorGroup.Disabled, key, QColor(DISABLED))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    if (sys.platform == 'win32' and sys.getwindowsversion().build >= 22000
            and app.platformName() == 'windows'):
        app.installEventFilter(_DialogCaptionFilter(app))
