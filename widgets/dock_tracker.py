"""查询 Windows 前台窗口、焦点与显示器，协调吸附目标和层级。"""
import os
from time import monotonic

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication

from services.process_matcher import dock_targets, get_window_process_name, matches_process_filter
from services.window_filters import is_shell_surface_window, is_visible_window
from services.window_activation import get_focused_window
from utils import logger
from widgets.dock_geometry import logical_rect

try:
    import win32api
    import win32process
    import win32gui
    import ctypes
    from ctypes import wintypes, windll, byref, sizeof
    HAS_WIN32 = True
except ImportError:
    HAS_WIN32 = False
    win32gui = None
    ctypes = None
    wintypes = None
    windll = None
    byref = None
    sizeof = None


def window_frame(hwnd):
    rect = wintypes.RECT()
    DWMWA_EXTENDED_FRAME_BOUNDS = 9
    result = windll.dwmapi.DwmGetWindowAttribute(
        ctypes.c_void_p(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS,
        byref(rect), sizeof(rect)
    )
    if result != 0:
        rect.left, rect.top, rect.right, rect.bottom = win32gui.GetWindowRect(hwnd)

    monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))
    screen = next((s for s in QApplication.screens()
                   if s.name().casefold() == monitor['Device'].casefold()), None)
    origin_x, origin_y = monitor['Monitor'][:2]
    if screen is None:
        # Qt 有时返回显示器型号而非 Win32 设备名。
        screen = QApplication.screenAt(QPoint(origin_x, origin_y)) or QApplication.primaryScreen()
    if screen is None:
        return
    return logical_rect(rect, (origin_x, origin_y), screen.geometry().topLeft(),
                        screen.devicePixelRatio()), screen.availableGeometry()


class DockTrackerMixin:
    TRACK_MS = 100
    STANDBY_MS = 250

    def _matches_target(self, hwnd, pid):
        settings = getattr(self.parent_app, 'settings', {})
        mode = settings.get('dock_filter_mode')
        if mode not in ('custom', 'whitelist'):
            self._filter_cache = None
            return True
        raw = settings.get('dock_target_processes')
        key = (hwnd, pid, mode, tuple(raw) if isinstance(raw, list) else raw)
        now = monotonic()
        # 仅短暂缓存进程筛选结果。每轮仍校验可见性、前台进程和输入焦点。
        if self._filter_cache:
            previous, expires, accepted = self._filter_cache
            if previous == key and now < expires:
                return accepted
        process = get_window_process_name(hwnd)
        if not process:
            self._filter_cache = None
            return False
        accepted = matches_process_filter(process, *dock_targets(settings))
        self._filter_cache = key, now + 1.0, accepted
        return accepted

    def _clear_target(self):
        self.last_tracked_hwnd = self.last_tracked_focus_hwnd = None
        self._foreground_target = None

    def update_position(self):
        if not HAS_WIN32 or not win32gui:
            return
        try:
            tracked = self.last_tracked_hwnd
            pinned = self._orientation == '右侧' and self.pin_btn.isChecked()
            if tracked and not is_visible_window(tracked, win32gui):
                self._clear_target()
                self._filter_cache = None
                if not pinned:
                    self._hide_until_target()
            if self._resize_origin or self._move_offset is not None:
                return
            if QApplication.activeModalWidget() is not None:
                self._foreground_target = None
                return
            hwnd = win32gui.GetForegroundWindow()
            if not is_visible_window(hwnd, win32gui) or is_shell_surface_window(hwnd, win32gui):
                self._foreground_target = None
                return
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if pid == os.getpid():
                self._foreground_target = None
                return
            if not pid or not self._matches_target(hwnd, pid):
                self._clear_target()
                if not pinned:
                    self._hide_until_target()
                return

            if hwnd != tracked:
                self._manual_position = False
            self.last_tracked_hwnd = hwnd
            self.last_tracked_focus_hwnd = get_focused_window(hwnd, win32gui, windll.user32)
            if self._standby_hidden:
                self.show()
                self._standby_hidden = False
                self.position_timer.setInterval(self.TRACK_MS)
            if hwnd != self._foreground_target:
                self._foreground_target = hwnd
                self.raise_()
            if self._orientation == '右侧' and (pinned or self._manual_position):
                return

            frame = window_frame(hwnd)
            if frame is not None:
                self._place_dock(*frame)
        except Exception as error:
            logger.error('吸附窗口跟踪失败: %s', error)

    def _hide_until_target(self):
        self._foreground_target = None
        if self.isVisible():
            self._standby_hidden = True
            self.position_timer.setInterval(self.STANDBY_MS)
            self.hide()
