"""QuickReply 界面主题，包含 Qt 控件、列表绘制、字号与 Windows 对话框标题栏。"""
import ctypes
import sys
from functools import lru_cache

from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QDialog

SEARCH_HINT = '搜索全部分组的话术或标签（多关键词用空格分隔）'

CANVAS = '#f2f5f9'
SURFACE = '#ffffff'
TINT = '#e6effc'
SELECTED = '#cfe3ff'
HOVER = '#eaf2fd'
BORDER = '#bfcede'
FOCUS = '#285fae'
INK = '#25364c'
MUTED = '#4b5c74'
ACCENT = '#214f91'
DISABLED = '#606e81'
HIGHLIGHT_BG = '#ffe8ad'
HIGHLIGHT_FG = '#46300c'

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
        'SEND_BG': '#245da7',
        'SEND_HOVER': '#184a90',
        'SEND_FG': '#ffffff',
    },
    'dark': {
        'CANVAS': '#131b29',
        'SURFACE': '#1c2738',
        'TINT': '#23354a',
        'SELECTED': '#294b63',
        'HOVER': '#23384d',
        'BORDER': '#475d75',
        'FOCUS': '#80d8d1',
        'INK': '#edf1f9',
        'MUTED': '#bccde1',
        'ACCENT': '#a9d6ff',
        'DISABLED': '#8696af',
        'HIGHLIGHT_BG': '#725119',
        'HIGHLIGHT_FG': '#fff2be',
        'SEND_BG': '#78cfc8',
        'SEND_HOVER': '#99ded8',
        'SEND_FG': '#102e34',
    },
    'lavender': {
        'CANVAS': '#f3f0fa',
        'SURFACE': '#fffdff',
        'TINT': '#ece4f7',
        'SELECTED': '#e4d6fa',
        'HOVER': '#f2ebfc',
        'BORDER': '#d5c9e5',
        'FOCUS': '#8355bc',
        'INK': '#322443',
        'MUTED': '#594869',
        'ACCENT': '#5b3091',
        'DISABLED': '#776886',
        'HIGHLIGHT_BG': '#ffe5a0',
        'HIGHLIGHT_FG': '#4d360d',
        'SEND_BG': '#7044ab',
        'SEND_HOVER': '#59328f',
        'SEND_FG': '#ffffff',
    },
    'teal': {
        'CANVAS': '#edf6f3',
        'SURFACE': '#fbfefc',
        'TINT': '#dcefe8',
        'SELECTED': '#c3e9dc',
        'HOVER': '#e3f4ed',
        'BORDER': '#bdd9ce',
        'FOCUS': '#237663',
        'INK': '#1d3831',
        'MUTED': '#405d56',
        'ACCENT': '#105d4b',
        'DISABLED': '#57736a',
        'HIGHLIGHT_BG': '#f4e6aa',
        'HIGHLIGHT_FG': '#3b3517',
        'SEND_BG': '#126d59',
        'SEND_HOVER': '#0c5546',
        'SEND_FG': '#ffffff',
    },
    'amber': {
        'CANVAS': '#f6f1ea',
        'SURFACE': '#fffcf7',
        'TINT': '#f0e5d8',
        'SELECTED': '#f6d8be',
        'HOVER': '#f9ecdf',
        'BORDER': '#ddc8b7',
        'FOCUS': '#9b5b3c',
        'INK': '#3e2e27',
        'MUTED': '#6b5549',
        'ACCENT': '#783c20',
        'DISABLED': '#7b655a',
        'HIGHLIGHT_BG': '#ffdd8b',
        'HIGHLIGHT_FG': '#4b2c11',
        'SEND_BG': '#934825',
        'SEND_HOVER': '#87462d',
        'SEND_FG': '#fff8ef',
    },
    'berry': {
        'CANVAS': '#f9f0f3',
        'SURFACE': '#fffafb',
        'TINT': '#f3e4e9',
        'SELECTED': '#f7d4e1',
        'HOVER': '#fbe7ef',
        'BORDER': '#dfc5cf',
        'FOCUS': '#a0516c',
        'INK': '#432c38',
        'MUTED': '#694758',
        'ACCENT': '#843151',
        'DISABLED': '#816170',
        'HIGHLIGHT_BG': '#ffe5a8',
        'HIGHLIGHT_FG': '#4a2e14',
        'SEND_BG': '#843151',
        'SEND_HOVER': '#762645',
        'SEND_FG': '#fff8fb',
    },
}

THEME_LABELS = {
    'light': '浅色',
    'dark': '深色',
    'lavender': '雾紫',
    'teal': '松石绿',
    'amber': '暖橙',
    'berry': '莓红',
}

_ACTIVE_THEME = 'light'
_CAPTION_FILTER = None


def current_theme_name():
    return _ACTIVE_THEME


def current_theme_colors():
    return THEMES.get(_ACTIVE_THEME, THEMES['light'])


@lru_cache(maxsize=128)
def badge_text_color(background):
    # 按相对亮度选择对比度更高的黑字或白字。以解析后的 RGB 为键。
    rgb = QColor(background)
    channels = (rgb.redF(), rgb.greenF(), rgb.blueF())
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    luminance = sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
    return '#000000' if (luminance + 0.05) ** 2 >= 0.0525 else '#ffffff'


def build_stylesheet(colors, font_size=None):
    c = colors
    font_rule = f"QListWidget, EntryListWidget, QMenu {{ font-size: {int(font_size)}pt; }}" if font_size else ''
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
    QPushButton#shortcutButton {{
        background: {c['TINT']}; color: {c['ACCENT']}; border: 1px solid {c['BORDER']};
        border-radius: 5px; padding: 3px 6px;
    }}
    QPushButton#shortcutButton:hover, QPushButton#shortcutButton:focus {{
        background: {c['SELECTED']}; border-color: {c['FOCUS']};
    }}
    QPushButton:hover {{ background: {c['HOVER']}; }}
    QPushButton#primaryButton:enabled, QPushButton:default:enabled {{
        background: {c['TINT']}; color: {c['ACCENT']}; border-color: {c['FOCUS']};
    }}
    QPushButton:pressed, QPushButton:checked, QPushButton#primaryButton:enabled:hover,
    QPushButton:default:enabled:hover {{ background: {c['SELECTED']}; }}
    QPushButton:checked, QPushButton#dockPinButton:checked {{ background: {c['SELECTED']}; border-color: {c['FOCUS']}; }}
    QPushButton#directSendButton:enabled {{
        background: {c['SEND_BG']}; color: {c['SEND_FG']}; border-color: {c['FOCUS']};
    }}
    QPushButton#directSendButton:enabled:hover, QPushButton#directSendButton:enabled:pressed {{
        background: {c['SEND_HOVER']};
    }}
    QPushButton#directSendButton:enabled:focus {{ border-color: {c['SEND_FG']}; }}
    QPushButton:disabled {{ background: {c['CANVAS']}; color: {c['DISABLED']}; border-color: {c['BORDER']}; }}
    QLineEdit, QTextEdit, QPlainTextEdit, QListWidget, EntryListWidget, QComboBox, QAbstractSpinBox {{
        background: {c['SURFACE']}; color: {c['INK']}; border: 1px solid {c['BORDER']}; border-radius: 4px;
        selection-background-color: {c['SELECTED']}; selection-color: {c['INK']};
    }}
    QLineEdit, QTextEdit, QPlainTextEdit {{ placeholder-text-color: {c['MUTED']}; }}
    QLineEdit, QComboBox, QAbstractSpinBox {{ padding: 4px 7px; }}
    QPushButton:focus, CustomTitleBar QPushButton:focus, QLineEdit:focus,
    QComboBox:focus, QListWidget:focus, EntryListWidget:focus,
    QTextEdit:focus, QPlainTextEdit:focus, QAbstractSpinBox:focus {{
        border-color: {c['FOCUS']};
    }}
    QListWidget::item, EntryListWidget::item {{ padding: 4px 7px; border-radius: 3px; }}
    QListWidget::item:hover:!selected, EntryListWidget::item:hover:!selected,
    QMenu::item:hover {{ background: {c['HOVER']}; color: {c['INK']}; }}
    QListWidget::item:selected, EntryListWidget::item:selected,
    QListWidget::item:selected:hover, EntryListWidget::item:selected:hover,
    QMenu::item:selected {{ background: {c['SELECTED']}; color: {c['INK']}; }}
    QListWidget::item:selected {{ border-left: 3px solid {c['ACCENT']}; padding-left: 4px; }}
    QMenu, QToolTip {{ background: {c['SURFACE']}; color: {c['INK']}; border: 1px solid {c['BORDER']}; padding: 3px; }}
    QMenu::item {{ padding: 5px 18px; }}
    QSplitter::handle {{ background: {c['BORDER']}; width: 2px; }}
    {font_rule}
"""


class _DialogCaptionFilter(QObject):
    """Windows 原生标题栏不参与 Qt 样式表绘制。"""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, QDialog) and obj.isWindow():
            c = current_theme_colors()
            hwnd = ctypes.c_void_p(int(obj.winId()))
            dark_val = ctypes.c_int(_ACTIVE_THEME == 'dark')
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
    if not app.property('quickreply_fusion'):
        app.setStyle('Fusion')
        app.setProperty('quickreply_fusion', True)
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
    stylesheet = build_stylesheet(c, font_size=font_size)
    if app.styleSheet() != stylesheet:
        app.setStyleSheet(stylesheet)
    if (sys.platform == 'win32' and sys.getwindowsversion().build >= 22000
            and app.platformName() == 'windows'):
        if _CAPTION_FILTER is None:
            _CAPTION_FILTER = _DialogCaptionFilter(app)
            app.installEventFilter(_CAPTION_FILTER)
