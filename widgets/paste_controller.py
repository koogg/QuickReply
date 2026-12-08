import os
import re
import ctypes as _ctypes
import time
from html import unescape

from PyQt6.QtCore import QTimer, QMimeData, QUrl
from PyQt6.QtGui import QImage, QTextDocumentFragment
from PyQt6.QtWidgets import QApplication

from config import (
    APP_NAME, MEDIA_BASE_DIR, PASTE_ENTER_DELAY_MS,
    PASTE_FILE_DELAY_MS, PASTE_TEXT_DELAY_MS,
)
from services.media_paths import resolve_media_path
from services.window_activation import (
    activate_window, send_ctrl_v, send_enter, target_focus_restored,
)
from utils import logger, normalize_legacy_reply_breaks


WM_PASTE = 0x0302
PASTE_MEDIA_RE = re.compile(
    r'<a\b[^>]*\bhref\s*=\s*(?P<quote>["\'])'
    r'(?P<path>[^"\']+)(?P=quote)[^>]*>.*?</a\s*>'
    r'''|<img\b(?:[^>"']|"[^"]*"|'[^']*')*?\s+src\s*=\s*'''
    r'''(?:"(?P<img_double>[^"]*)"|'(?P<img_single>[^']*)'|(?P<img_bare>[^\s"'=<>`]+))'''
    r'''(?:[^>"']|"[^"]*"|'[^']*')*>''',
    re.IGNORECASE | re.DOTALL,
)

class PasteControllerMixin:
    """粘贴 / 发送话术的全部逻辑。

    通过 self 访问主窗口的目标句柄和有序粘贴队列，
    由 KefuHelperApp 继承混入。
    """

    def _do_paste_text(self, html_content, target_hwnd=None, target_focus_hwnd=None,
                       auto_enter=None, normalize_legacy_breaks=True):
        sequence_id = getattr(self, '_paste_sequence_id', 0) + 1
        self._paste_sequence_id = sequence_id
        if not target_hwnd:
            self._finish_paste()
            logger.warning('未获取目标窗口，已取消粘贴')
            self._notify_paste_failure('未检测到目标聊天窗口，粘贴已取消')
            return
        settings = getattr(self, 'settings', {}) or {}
        if auto_enter is None:
            auto_enter = settings.get('send_mode', 'paste_only') == 'paste_and_enter'
        if settings.get('restore_clipboard_after_paste', False):
            self._saved_clipboard_snapshot = self._snapshot_clipboard()
        else:
            self._saved_clipboard_snapshot = None
        self._paste_target_hwnd = target_hwnd
        self._paste_target_focus_hwnd = target_focus_hwnd
        self._paste_operations = iter(self._build_paste_operations(
            html_content, auto_enter=auto_enter, normalize_legacy_breaks=normalize_legacy_breaks,
        ))
        self._run_next_paste_operation(sequence_id)

    def _build_paste_operations(self, html_content, *, auto_enter=False, normalize_legacy_breaks=True):
        """按顺序粘贴富文本、图片和文件，仅在直发模式下追加一次回车。"""
        html = html_content or ''
        if normalize_legacy_breaks:
            html = normalize_legacy_reply_breaks(html)
        abs_base = os.path.abspath(MEDIA_BASE_DIR)
        operations = []
        cursor = 0
        for match in PASTE_MEDIA_RE.finditer(html):
            attachment = match.group('path')
            if attachment is not None:
                kind = 'file'
                full_path = resolve_media_path(abs_base, attachment, must_exist=True)
            else:
                kind = 'image'
                source = match.group('img_double') or match.group('img_single') or match.group('img_bare') or ''
                full_path = resolve_media_path(abs_base, unescape(source))
            if not full_path:
                continue
            self._append_html_operation(operations, html[cursor:match.start()])
            operations.append((kind, full_path))
            cursor = match.end()
        self._append_html_operation(operations, html[cursor:])
        if auto_enter and operations:
            operations.append(('enter',))
        return operations

    def _append_html_operation(self, operations, html_fragment):
        if not html_fragment:
            return
        fragment = QTextDocumentFragment.fromHtml(html_fragment)
        plain = fragment.toPlainText()
        if not plain and not re.search(r'<img\b', html_fragment, re.IGNORECASE):
            return
        # 分割点可能位于完整 Qt HTML 文档中间，重新序列化为独立有效片段。
        operations.append(('html', fragment.toHtml(), plain))

    def _run_next_paste_operation(self, sequence_id):
        if sequence_id != self._paste_sequence_id:
            return
        operation = next(self._paste_operations, None)
        if operation is None:
            self._finish_paste()
            return

        if operation[0] == 'enter':
            QTimer.singleShot(
                30,
                lambda: self._paste_enter_operation(sequence_id, PASTE_ENTER_DELAY_MS),
            )
            return

        mime = QMimeData()
        if operation[0] == 'file':
            mime.setUrls([QUrl.fromLocalFile(operation[1])])
            next_delay = PASTE_FILE_DELAY_MS
        elif operation[0] == 'image':
            bitmap = QImage(operation[1])
            if bitmap.isNull():
                self._finish_paste()
                self._notify_paste_failure(f'无法读取话术图片「{os.path.basename(operation[1])}」，已停止粘贴。')
                return
            mime.setImageData(bitmap)
            next_delay = PASTE_FILE_DELAY_MS
        else:
            mime.setHtml(operation[1])
            mime.setText(operation[2])
            next_delay = PASTE_TEXT_DELAY_MS
        QApplication.clipboard().setMimeData(mime)
        QTimer.singleShot(
            50,
            lambda: self._paste_current_operation(sequence_id, next_delay),
        )

    def _paste_current_operation(self, sequence_id, next_delay):
        if sequence_id != self._paste_sequence_id:
            return
        if not self._paste_ctrl_v():
            self._finish_paste()
            return
        QTimer.singleShot(
            next_delay,
            lambda: self._run_next_paste_operation(sequence_id),
        )

    def _paste_enter_operation(self, sequence_id, next_delay):
        if sequence_id != self._paste_sequence_id:
            return
        if not self._send_enter_key():
            self._finish_paste()
            return
        QTimer.singleShot(
            next_delay,
            lambda: self._run_next_paste_operation(sequence_id),
        )

    def _finish_paste(self):
        self._paste_target_hwnd = None
        self._paste_target_focus_hwnd = None
        self._paste_operations = iter(())
        snapshot = getattr(self, '_saved_clipboard_snapshot', None)
        self._saved_clipboard_snapshot = None
        if snapshot is not None and QApplication.instance() is not None:
            QTimer.singleShot(80, lambda: self._restore_clipboard(snapshot))

    @staticmethod
    def _snapshot_clipboard():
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

    @staticmethod
    def _restore_clipboard(snapshot):
        if snapshot is not None and QApplication.instance() is not None:
            QApplication.clipboard().setMimeData(snapshot)

    def _notify_paste_failure(self, message):
        tray = getattr(self, 'tray_icon', None)
        if tray is not None:
            try:
                from PyQt6.QtWidgets import QSystemTrayIcon
                if QSystemTrayIcon.supportsMessages():
                    tray.showMessage(APP_NAME, message, QSystemTrayIcon.MessageIcon.Warning, 2500)
            except Exception:
                pass

    def _ensure_target_focus(self):
        hwnd = self._paste_target_hwnd
        focus_hwnd = self._paste_target_focus_hwnd
        import win32gui
        user32 = _ctypes.windll.user32
        kernel32 = _ctypes.windll.kernel32
        activate_window(hwnd, win32gui, user32, kernel32, focus_hwnd)
        started_at = time.monotonic()
        # Chromium 类窗口需要时间处理激活消息。
        time.sleep(0.10)
        retried = False
        while not target_focus_restored(hwnd, focus_hwnd, win32gui, user32):
            elapsed = time.monotonic() - started_at
            if elapsed >= 0.35:
                logger.warning('目标输入焦点恢复超时，已取消粘贴: hwnd=%s', hwnd)
                self._notify_paste_failure('目标窗口焦点恢复超时，已取消发送')
                return None
            if not retried and elapsed >= 0.15:
                activate_window(hwnd, win32gui, user32, kernel32, focus_hwnd)
                retried = True
            time.sleep(0.025)
        return win32gui, user32, hwnd, focus_hwnd

    def _paste_ctrl_v(self):
        try:
            ctx = self._ensure_target_focus()
            if ctx is None:
                return False
            win32gui, user32, hwnd, focus_hwnd = ctx
            if send_ctrl_v(user32):
                return True
            if focus_hwnd and target_focus_restored(hwnd, focus_hwnd, win32gui, user32):
                win32gui.PostMessage(focus_hwnd, WM_PASTE, 0, 0)
                return True
            logger.warning('Ctrl+V 发送失败，已取消粘贴: hwnd=%s', hwnd)
            self._notify_paste_failure('模拟粘贴失败，请确认目标输入框可用')
        except Exception as e:
            logger.error('粘贴失败: %s', e)
            self._notify_paste_failure(f'粘贴失败: {e}')
        return False

    def _send_enter_key(self):
        try:
            ctx = self._ensure_target_focus()
            if ctx is None:
                return False
            _, user32, hwnd, _ = ctx
            if send_enter(user32):
                return True
            logger.warning('回车发送失败: hwnd=%s', hwnd)
        except Exception as e:
            logger.error('回车发送失败: %s', e)
        return False
