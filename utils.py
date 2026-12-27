import sys
import os
import logging

from PyQt6.QtCore import Qt, QPoint, QRect
from PyQt6.QtGui import QIcon, QPainter, QColor, QBrush, QPen, QPolygon, QPixmap

from config import TRAY_ICON_PATH

def get_resource_path(relative_path):
    # 打包后：exe 同级 > _internal/ 子目录 > _MEIPASS 解压目录
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(sys.executable)
        for base in (exe_dir, os.path.join(exe_dir, '_internal')):
            candidate = os.path.join(base, relative_path)
            if os.path.exists(candidate):
                return candidate
    if hasattr(sys, '_MEIPASS'):
        return os.path.join(sys._MEIPASS, relative_path)
    # 开发态
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), relative_path)


def configure_logging():
    logger = logging.getLogger('QuickReply')
    if logger.handlers:
        return logger
    logger.setLevel(logging.DEBUG)
    formatter = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')
    try:
        log_path = get_resource_path('error.log')
        fh = logging.FileHandler(log_path, encoding='utf-8')
        fh.setFormatter(formatter)
        logger.addHandler(fh)
    except Exception:
        pass
    if sys.stderr is not None:
        try:
            ch = logging.StreamHandler()
            ch.setFormatter(formatter)
            logger.addHandler(ch)
        except Exception:
            pass
    logger.propagate = False
    return logger


logger = configure_logging()


def create_default_icon():
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QBrush(QColor(51, 153, 255)))
    painter.setPen(QPen(Qt.PenStyle.NoPen))
    painter.drawEllipse(2, 2, 60, 60)
    painter.setBrush(QBrush(QColor(255, 255, 255)))
    painter.drawRoundedRect(QRect(14, 16, 36, 24), 4, 4)
    tail = QPolygon([QPoint(20, 40), QPoint(28, 40), QPoint(16, 50)])
    painter.drawPolygon(tail)
    painter.setBrush(QBrush(QColor(51, 153, 255)))
    painter.drawEllipse(20, 25, 6, 6)
    painter.drawEllipse(29, 25, 6, 6)
    painter.drawEllipse(38, 25, 6, 6)
    painter.end()
    return QIcon(pixmap)


def get_default_icon():
    icon_path = get_resource_path(TRAY_ICON_PATH)
    if os.path.exists(icon_path):
        return QIcon(icon_path)
    return create_default_icon()
