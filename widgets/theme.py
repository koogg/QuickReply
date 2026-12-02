"""QuickReply 浅色 / 深色主题，包含 Qt 控件、列表绘制、字号与 Windows 对话框标题栏。"""
import ctypes
import sys

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QDialog

SEARCH_HINT = '搜索全部分组的话术或标签（多关键词用空格分隔）'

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
HIGHLIGHT_BG = '#fde68a'
HIGHLIGHT_FG = '#1f2937'

THEMES = {
    'light': {
        'CANVAS': CANVAS,
        'SURFACE': SURFACE,
        'TINT': TINT,
        'SELECTED': SELECTED,
        'HOVER': HOVER,
        'BORDER': BORDER,
        'FOCUS': FOCUS,
        'INK': INK,
        'MUTED': MUTED,
        'ACCENT': ACCENT,
        'DISABLED': DISABLED,
        'HIGHLIGHT_BG': HIGHLIGHT_BG,
        'HIGHLIGHT_FG': HIGHLIGHT_FG,
    },
    'dark': {
        'CANVAS': '#181c22',
        'SURFACE': '#20252d',
        'TINT': '#252c36',
        'SELECTED': '#2e475e',
        'HOVER': '#2a313c',
        'BORDER': '#374151',
        'FOCUS': '#60a5fa',
        'INK': '#e5edf5',
        'MUTED': '#94a3b8',
        'ACCENT': '#7dd3fc',
        'DISABLED': '#64748b',
        'HIGHLIGHT_BG': '#92400e',
        'HIGHLIGHT_FG': '#fef3c7',
    },
}

_ACTIVE_THEME = 'light'
_CAPTION_FILTER = None


def current_theme_name():
    return _ACTIVE_THEME


def current_theme_colors():
    return THEMES.get(_ACTIVE_THEME, THEMES['light'])


def build_stylesheet(colors, font_size=None):
    c = colors
    font_rule = f"QListWidget, QMenu {{ font-size: {int(font_size)}pt; }}" if font_size else ''
    return f"""
    QWidget {{ font-family: 'Microsoft YaHei UI'; }}
    QMainWindow, QDialog, QuickSelectPopup, FloatingSearchWidget {{ background: {c['CANVAS']}; color: {c['INK']}; }}
    CustomTitleBar {{ background: {c['TINT']}; border-bottom: 1px solid {c['BORDER']}; }}
    CustomTitleBar QLabel {{ color: {c['INK']}; }}
    CustomTitleBar QPushButton, QuickSelectPopup QPushButton {{
        background: transparent; color: {c['ACCENT']}; border: 1px solid transparent; padding: 0;
    }}
    CustomTitleBar QPushButton:hover, QuickSelectPopup QPushButton:hover {{ background: {c['SELECTED']}; }}
    QLabel#emptyState, QLabel#helperText {{ color: {c['MUTED']}; }}
    QTabWidget::pane {{ border: 1px solid {c['BORDER']}; }}
    QTabBar::tab {{ background: {c['CANVAS']}; color: {c['MUTED']}; padding: 6px 10px; }}
    QTabBar::tab:selected {{ background: {c['SURFACE']}; color: {c['ACCENT']}; border-bottom: 2px solid {c['FOCUS']}; }}
    QGroupBox {{
        background: {c['SURFACE']}; border: 1px solid {c['BORDER']}; border-radius: 6px;
        margin-top: 10px; padding: 9px 8px 6px; font-weight: bold; color: {c['ACCENT']};
    }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; }}
    QPushButton {{
        background: {c['SURFACE']}; color: {c['INK']}; border: 1px solid {c['BORDER']};
        border-radius: 4px; padding: 4px 8px;
    }}
    QPushButton:hover {{ background: {c['HOVER']}; }}
    QPushButton#primaryButton:enabled, QPushButton:default:enabled {{
        background: {c['TINT']}; color: {c['ACCENT']}; border-color: {c['FOCUS']};
    }}
    QPushButton:pressed, QPushButton:checked, QPushButton#primaryButton:enabled:hover,
    QPushButton:default:enabled:hover {{ background: {c['SELECTED']}; }}
    QPushButton:disabled {{ background: {c['CANVAS']}; color: {c['DISABLED']}; border-color: {c['BORDER']}; }}
    QLineEdit, QTextEdit, QPlainTextEdit, QListWidget, QComboBox, QAbstractSpinBox {{
        background: {c['SURFACE']}; color: {c['INK']}; border: 1px solid {c['BORDER']}; border-radius: 4px;
        selection-background-color: {c['SELECTED']}; selection-color: {c['INK']};
    }}
    QLineEdit, QComboBox, QAbstractSpinBox {{ padding: 4px 7px; }}
    QPushButton:focus, CustomTitleBar QPushButton:focus, QLineEdit:focus,
    QComboBox:focus, QListWidget:focus, QTextEdit:focus, QPlainTextEdit:focus, QAbstractSpinBox:focus {{
        border-color: {c['FOCUS']};
    }}
    QListWidget::item {{ padding: 4px 7px; border-radius: 3px; }}
    QListWidget::item:hover:!selected, QMenu::item:hover {{ background: {c['HOVER']}; color: {c['INK']}; }}
    QListWidget::item:selected, QListWidget::item:selected:hover,
    QMenu::item:selected {{ background: {c['SELECTED']}; color: {c['INK']}; }}
    QMenu, QToolTip {{ background: {c['SURFACE']}; color: {c['INK']}; border: 1px solid {c['BORDER']}; padding: 3px; }}
    QMenu::item {{ padding: 5px 18px; }}
    QSplitter::handle {{ background: {c['BORDER']}; width: 2px; }}
    {font_rule}
"""


STYLE = build_stylesheet(THEMES['light'])


class _DialogCaptionFilter(QObject):
    """Windows 原生标题栏不参与 Qt 样式表绘制。"""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, QDialog) and obj.isWindow():
            c = current_theme_colors()
            hwnd = ctypes.c_void_p(int(obj.winId()))
            if _ACTIVE_THEME == 'dark':
                dark_val = ctypes.c_int(1)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, 20, ctypes.byref(dark_val), ctypes.sizeof(dark_val)
                )
            for attribute, color in ((35, c['TINT']), (36, c['INK'])):  # DWMWA_CAPTION_COLOR / TEXT_COLOR
                rgb = QColor(color)
                value = ctypes.c_uint32(rgb.red() | rgb.green() << 8 | rgb.blue() << 16)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
                )
        return False


def apply_theme(app, theme_name='light', font_size=None):
    global _ACTIVE_THEME, _CAPTION_FILTER
    _ACTIVE_THEME = theme_name if theme_name in THEMES else 'light'
    c = THEMES[_ACTIVE_THEME]
    app.setStyle('Fusion')
    palette = app.style().standardPalette()
    role = QPalette.ColorRole
    for key, color in (
        (role.Window, c['CANVAS']), (role.Base, c['SURFACE']), (role.AlternateBase, c['HOVER']),
        (role.WindowText, c['INK']), (role.Text, c['INK']), (role.Button, c['SURFACE']),
        (role.ButtonText, c['INK']), (role.Highlight, c['SELECTED']), (role.HighlightedText, c['INK']),
        (role.PlaceholderText, c['MUTED']), (role.ToolTipBase, c['SURFACE']), (role.ToolTipText, c['INK']),
        (role.Link, c['ACCENT']), (role.Accent, c['FOCUS']),
    ):
        palette.setColor(key, QColor(color))
    for key in (role.ButtonText, role.WindowText, role.Text):
        palette.setColor(QPalette.ColorGroup.Disabled, key, QColor(c['DISABLED']))
    app.setPalette(palette)
    app.setStyleSheet(build_stylesheet(c, font_size=font_size))
    if (sys.platform == 'win32' and sys.getwindowsversion().build >= 22000
            and app.platformName() == 'windows'):
        if _CAPTION_FILTER is None:
            _CAPTION_FILTER = _DialogCaptionFilter(app)
            app.installEventFilter(_CAPTION_FILTER)


def apply_light_theme(app):
    apply_theme(app, 'light')
