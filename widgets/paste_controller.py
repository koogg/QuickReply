import os
import re
import ctypes as _ctypes
import time

from PyQt6.QtCore import QTimer, QMimeData, QUrl
from PyQt6.QtGui import QClipboard, QImage, QTextDocumentFragment
from PyQt6.QtWidgets import QApplication

from config import (
    APP_NAME, MEDIA_BASE_DIR, PASTE_ENTER_DELAY_MS,
    PASTE_FILE_DELAY_MS, PASTE_TEXT_DELAY_MS,
)
from services.clipboard_service import clipboard_sequence, restore_clipboard, snapshot_clipboard
from services.paste_queue import PasteQueue, PasteTask
from services.media_paths import resolve_media_path
from services.media_references import PASTE_MEDIA_RE, media_value, is_media_reference
from services.window_activation import (
    activate_window, send_ctrl_v, send_enter, target_focus_restored,
)
from services.search_service import normalize_legacy_reply_breaks
from utils import logger


WM_PASTE = 0x0302


class PasteControllerMixin:
    """粘贴 / 发送话术的全部逻辑。

    通过 self 访问主窗口的目标句柄和有序粘贴队列，
    由 KefuHelperApp 继承混入。
    """

    def _do_paste_text(self, html_content, target_hwnd=None, target_focus_hwnd=None,
                       auto_enter=None, normalize_legacy_breaks=True, usage_entry=None):
        if not target_hwnd:
            self._notify_paste_failure('未检测到目标聊天窗口，粘贴已取消')
            return
        busy = getattr(self, '_paste_target_hwnd', None)
        settings = getattr(self, 'settings', {}) or {}
        if auto_enter is None:
            auto_enter = settings.get('send_mode', 'paste_only') == 'paste_and_enter'
        try:
            if busy:
                self._paste_queue.check_target(target_hwnd, target_focus_hwnd)
            operations = self._build_paste_operations(
                html_content, auto_enter=auto_enter, normalize_legacy_breaks=normalize_legacy_breaks,
                validate=True,
            )
        except (OSError, ValueError) as exc:
            if not busy:
                self._paste_target_hwnd = None
            self._notify_paste_failure(str(exc))
            return
        if not operations:
            return
        task = PasteTask(operations, target_hwnd, target_focus_hwnd, usage_entry)
        if busy:
            try:
                self._paste_queue.append(task)
            except ValueError as exc:
                self._notify_paste_failure(str(exc))
            return
        self._paste_queue = PasteQueue(task)
        self._saved_clipboard_snapshot = (
            snapshot_clipboard() if settings.get('restore_clipboard_after_paste') else None
        )
        self._clipboard_version = clipboard_sequence()
        self._clipboard_written = False
        self._keys_sent = False
        self._start_task(task)

    def _start_task(self, task):
        self._paste_sequence_id = getattr(self, '_paste_sequence_id', 0) + 1
        self._paste_target_hwnd = task.hwnd
        self._paste_target_focus_hwnd = task.focus
        self._paste_operations = iter(task.operations)
        self._run_next_paste_operation(self._paste_sequence_id)

    @staticmethod
    def _check_media(kind, path):
        if kind == 'image':
            image = QImage(path)
            if not image.isNull():
                return image
        elif os.path.isfile(path):
            try:
                with open(path, 'rb') as stream:
                    stream.read(1)
                return
            except OSError:
                pass
        raise ValueError(f'无法读取附件「{os.path.basename(path)}」，已停止粘贴。')

    def _build_paste_operations(self, html_content, *, auto_enter=False, normalize_legacy_breaks=True, validate=False):
        """按顺序粘贴富文本、图片和文件，仅在直发模式下追加一次回车。"""
        html = html_content or ''
        if normalize_legacy_breaks:
            html = normalize_legacy_reply_breaks(html)
        abs_base = os.path.abspath(MEDIA_BASE_DIR)
        operations = []
        cursor = 0
        for match in PASTE_MEDIA_RE.finditer(html):
            source = media_value(match)
            kind = 'file' if match.group(0)[:2].lower() == '<a' else 'image'
            full_path = resolve_media_path(abs_base, source)
            if not full_path:
                if validate and (is_media_reference(source) or source.startswith(('../', '/', 'file:'))
                                 or os.path.isabs(source)):
                    raise ValueError('附件路径无效，已停止粘贴。')
                continue
            if validate:
                self._check_media(kind, full_path)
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
            self._finish_paste(success=True)
            return
        if not self._clipboard_unchanged():
            return
        if operation[0] == 'enter':
            QTimer.singleShot(30, lambda: self._with_focus(sequence_id, True, PASTE_ENTER_DELAY_MS))
            return

        mime = QMimeData()
        if operation[0] in ('file', 'image'):
            try:
                image = self._check_media(*operation)
            except (OSError, ValueError) as exc:
                self._abort_paste(str(exc))
                return
            if image is None:
                mime.setUrls([QUrl.fromLocalFile(operation[1])])
            else:
                mime.setImageData(image)
            next_delay = PASTE_FILE_DELAY_MS
        else:
            mime.setHtml(operation[1])
            mime.setText(operation[2])
            next_delay = PASTE_TEXT_DELAY_MS
        if not self._clipboard_unchanged():
            return
        clipboard = QApplication.clipboard()
        before = self._clipboard_version
        clipboard.setMimeData(mime)
        self._clipboard_version = clipboard_sequence()
        if (self._clipboard_version == before and isinstance(clipboard, QClipboard)
                and QApplication.platformName() == 'windows'):
            self._abort_paste('写入剪贴板失败，已停止粘贴。')
            return
        self._clipboard_written = True
        QTimer.singleShot(50, lambda: self._with_focus(sequence_id, False, next_delay))

    def _clipboard_unchanged(self):
        if clipboard_sequence() == self._clipboard_version:
            return True
        self._abort_paste('剪贴板内容已变化，已取消剩余粘贴。')
        return False

    def _abort_paste(self, message):
        self._finish_paste()
        self._notify_paste_failure(message)

    def _finish_paste(self, success=False):
        self._paste_sequence_id += 1
        entry = self._paste_queue.active.entry
        if success and entry is not None:
            for group, entries in self.data.items():
                index = next((i for i, item in enumerate(entries) if item is entry), None)
                if index is not None:
                    self.record_entry_usage(group, index)
                    break
        next_task = self._paste_queue.complete(success=success)
        if next_task:
            self._start_task(next_task)
            return
        self._paste_target_hwnd = None
        self._paste_target_focus_hwnd = None
        self._paste_operations = iter(())
        snapshot, self._saved_clipboard_snapshot = self._saved_clipboard_snapshot, None
        if snapshot is not None and self._clipboard_written and clipboard_sequence() == self._clipboard_version:
            restore_clipboard(snapshot)

    def _notify_paste_failure(self, message):
        tray = getattr(self, 'tray_icon', None)
        if tray is not None:
            try:
                from PyQt6.QtWidgets import QSystemTrayIcon
                if QSystemTrayIcon.supportsMessages():
                    tray.showMessage(APP_NAME, message, QSystemTrayIcon.MessageIcon.Warning, 2500)
            except Exception:
                pass

    def _with_focus(self, sequence_id, enter, delay):
        if sequence_id != self._paste_sequence_id:
            return
        started = time.monotonic()
        retried = False
        hwnd, focus = self._paste_target_hwnd, self._paste_target_focus_hwnd

        def check():
            nonlocal retried
            if sequence_id != self._paste_sequence_id:
                return
            try:
                if not self._clipboard_unchanged():
                    return
                if target_focus_restored(hwnd, focus, win32gui, user32):
                    self._deliver_key(sequence_id, enter, delay)
                    return
                elapsed = time.monotonic() - started
                if elapsed >= 0.35 or not self._target_available(win32gui):
                    self._abort_paste('目标窗口或输入焦点已变化，已停止粘贴。')
                    return
                if not retried and elapsed >= 0.15:
                    retried = True
                    activate_window(hwnd, win32gui, user32, kernel32, focus)
                QTimer.singleShot(25, check)
            except Exception as exc:
                logger.warning('焦点检查失败：%s', exc)
                self._abort_paste('无法确认目标窗口，已停止粘贴。')

        try:
            import win32gui
            user32, kernel32 = _ctypes.windll.user32, _ctypes.windll.kernel32
            if not self._target_available(win32gui):
                self._abort_paste('目标窗口已变化，已停止粘贴。')
                return
            if (getattr(self, '_keys_sent', False) and win32gui.GetForegroundWindow() == hwnd
                    and not target_focus_restored(hwnd, focus, win32gui, user32)):
                self._abort_paste('输入控件已变化，已停止粘贴。')
                return
            activate_window(hwnd, win32gui, user32, kernel32, focus)
            QTimer.singleShot(100, check)
        except Exception as exc:
            logger.warning('激活目标失败：%s', exc)
            self._abort_paste('无法激活目标窗口，已停止粘贴。')

    def _target_available(self, gui):
        foreground = gui.GetForegroundWindow()
        if not gui.IsWindow(self._paste_target_hwnd) or gui.IsIconic(self._paste_target_hwnd):
            return False
        if foreground == self._paste_target_hwnd:
            return True
        import win32process
        return bool(foreground and win32process.GetWindowThreadProcessId(foreground)[1] == os.getpid())

    def _deliver_key(self, sequence_id, enter, delay):
        if sequence_id != self._paste_sequence_id or not self._clipboard_unchanged():
            return
        if not (self._send_enter_key() if enter else self._paste_ctrl_v()):
            self._abort_paste('模拟按键失败，已取消剩余操作。')
            return
        self._keys_sent = True
        QTimer.singleShot(delay, lambda: self._run_next_paste_operation(sequence_id))

    def _paste_ctrl_v(self):
        import win32gui
        user32 = _ctypes.windll.user32
        hwnd, focus = self._paste_target_hwnd, self._paste_target_focus_hwnd
        if not target_focus_restored(hwnd, focus, win32gui, user32):
            return False
        if send_ctrl_v(user32):
            return True
        if focus and target_focus_restored(hwnd, focus, win32gui, user32):
            win32gui.PostMessage(focus, WM_PASTE, 0, 0)
            return True
        return False

    def _send_enter_key(self):
        import win32gui
        user32 = _ctypes.windll.user32
        return target_focus_restored(self._paste_target_hwnd, self._paste_target_focus_hwnd,
                                     win32gui, user32) and send_enter(user32)
