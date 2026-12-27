"""Windows 剪贴板版本号与 Qt 支持的格式快照，仅在界面线程调用。"""
import ctypes
import os

from PyQt6.QtCore import QMimeData
from PyQt6.QtWidgets import QApplication


def clipboard_sequence():
    return ctypes.windll.user32.GetClipboardSequenceNumber() if os.name == 'nt' else None


def snapshot_clipboard():
    if QApplication.instance() is None:
        return None
    clipboard = QApplication.clipboard()
    src = clipboard.mimeData()
    if src is None:
        return None
    copy = QMimeData()
    has_data = False
    if src.hasUrls():
        copy.setUrls(list(src.urls()))
        has_data = True
    if src.hasImage():
        copy.setImageData(src.imageData())
        has_data = True
    if src.hasHtml():
        copy.setHtml(src.html())
        has_data = True
    if src.hasText():
        copy.setText(src.text())
        has_data = True
    return copy if has_data else None

def restore_clipboard(snapshot):
    if snapshot is not None and QApplication.instance() is not None:
        QApplication.clipboard().setMimeData(snapshot)
