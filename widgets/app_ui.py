"""全局窗口标识、标准对话框译文和首页工具栏图标。"""
from functools import lru_cache

from PyQt6.QtCore import QByteArray, QLibraryInfo, QTranslator, Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from utils import get_default_icon
from widgets.iconfont_paths import PATHS
from widgets.theme import apply_theme, current_theme_colors


def configure_application_ui(app):
    # 主窗口可隐藏到托盘，退出由托盘菜单处理。
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(get_default_icon())
    translator = QTranslator(app)
    translations = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load('qtbase_zh_CN', translations):
        app.installTranslator(translator)
    apply_theme(app, 'light')


@lru_cache(maxsize=32)
def _cached_toolbar_icon(name, fill_color):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">'
           f'<path fill="{fill_color}" d="{PATHS[name]}"/></svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode('ascii')))
    icon = QIcon()
    for size in (18, 24, 36, 48, 72):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def toolbar_icon(name):
    return _cached_toolbar_icon(name, current_theme_colors()['ACCENT'])
