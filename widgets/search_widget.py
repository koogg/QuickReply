import os

from PyQt6.QtCore import Qt, QTimer, QPoint, QEvent
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QMenu,
    QListWidget, QListWidgetItem, QApplication, QComboBox, QPushButton, QLabel
)

from widgets.app_ui import toolbar_icon
from config import (
    MENU_PREVIEW_LENGTH, SETTINGS_DOCK_SAVE_DELAY_MS,
    SETTINGS_DOCK_WIDTH_DEFAULT, SETTINGS_DOCK_WIDTH_MAX,
    SETTINGS_DOCK_WIDTH_MIN,
)
from utils import extract_preview, truncate_preview, entry_matches, make_entry_label, split_search_terms, search_match_excerpt
from widgets.entry_delegate import EntryDelegate
from widgets.theme import SEARCH_HINT
from services.group_tree import format_group_display
from services.process_matcher import get_window_process_name, matches_process_filter
from services.window_filters import is_shell_surface_window
from services.window_activation import get_focused_window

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


class FloatingSearchWidget(QWidget):
    def __init__(self, parent_app=None):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowIcon(toolbar_icon('search'))
        self.parent_app = parent_app
        self.last_tracked_hwnd = None
        self.last_tracked_focus_hwnd = None
        self._orientation = None
        self._last_x = -1
        self._last_y = -1
        self._standby_hidden = False
        self.init_ui()

        self.position_timer = QTimer(self)
        self.position_timer.timeout.connect(self.update_position)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(self._do_search)
        self.pending_search_text = ''

        self._dock_save_timer = QTimer(self)
        self._dock_save_timer.setSingleShot(True)
        self._dock_save_timer.setInterval(SETTINGS_DOCK_SAVE_DELAY_MS)
        self._dock_save_timer.timeout.connect(self._flush_dock_width)
        self._dirty_dock_width = None

    def init_ui(self):

        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)

        self.right_header_widget = QWidget(self)
        header_layout = QHBoxLayout(self.right_header_widget)
        header_layout.setContentsMargins(4, 4, 4, 2)
        header_layout.setSpacing(4)
        self.group_combo = QComboBox(self.right_header_widget)
        self.group_combo.currentIndexChanged.connect(self._on_group_filter_changed)
        header_layout.addWidget(self.group_combo, 1)
        self.pin_btn = QPushButton('📌', self.right_header_widget)
        self.pin_btn.setCheckable(True)
        self.pin_btn.setFixedSize(26, 24)
        self.pin_btn.setToolTip('固定当前位置，不随聊天窗口移动')
        header_layout.addWidget(self.pin_btn)
        self.right_header_widget.hide()
        self.main_layout.addWidget(self.right_header_widget)

        self.search_edit = QLineEdit(self)
        self.search_edit.addAction(toolbar_icon('search'), QLineEdit.ActionPosition.LeadingPosition)
        self.search_edit.setPlaceholderText(SEARCH_HINT)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.installEventFilter(self)
        self.search_edit.returnPressed.connect(self.on_enter_pressed)
        self.search_edit.textChanged.connect(self.on_search_text_changed)
        self.main_layout.addWidget(self.search_edit)

        self.scope_label = QLabel(self)
        self.scope_label.setObjectName('helperText')
        self.scope_label.setContentsMargins(6, 2, 4, 2)
        self.scope_label.hide()
        self.main_layout.addWidget(self.scope_label)
        self.empty_label = QLabel(self)
        self.empty_label.setObjectName('emptyState')
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()
        self.main_layout.addWidget(self.empty_label, 1)
        self.result_list = QListWidget(self)
        self.result_list.setItemDelegate(EntryDelegate(self.result_list, numbered=True))
        self.result_list.itemClicked.connect(self._on_item_clicked)
        self.result_list.installEventFilter(self)
        self.result_list.hide()

        self.results_menu = None
        self._resizing = False
        self._resize_start_x = 0
        self._resize_start_w = 0

    def set_orientation(self, orientation):
        if self._orientation == orientation:
            if orientation == '右侧':
                self._enforce_right_width()
            return
        self._orientation = orientation
        self._last_x = -1
        self._last_y = -1
        self._rebuild_layout()

    def _rebuild_layout(self):
        is_right = self._orientation == '右侧'
        if is_right:
            dock_width = (
                self.parent_app.settings.get('dock_width', SETTINGS_DOCK_WIDTH_DEFAULT)
                if self.parent_app else SETTINGS_DOCK_WIDTH_DEFAULT
            )
            self.setMinimumWidth(dock_width)
            self.setMaximumWidth(dock_width)
            self.resize(dock_width, max(200, self.height()))
            self.setMinimumHeight(200)
            self.setMaximumHeight(800)
            self.search_edit.setFixedHeight(30)
            self.right_header_widget.show()
            if self.main_layout.indexOf(self.result_list) == -1:
                self.main_layout.addWidget(self.result_list)
            self.refresh_groups()
            if self.results_menu:
                self.results_menu.close()
                self.results_menu.deleteLater()
                self.results_menu = None
        else:
            self.right_header_widget.hide()
            self.scope_label.hide()
            self.empty_label.hide()
            self.setMinimumSize(200, 30)
            self.setMaximumSize(5000, 30)
            self.resize(self.width(), 30)
            self.setFixedHeight(30)
            self.search_edit.setFixedHeight(30)
            if self.main_layout.indexOf(self.result_list) != -1:
                self.main_layout.removeWidget(self.result_list)
            self.result_list.hide()

    def refresh_groups(self):
        """同步主窗口分组列表到右侧吸附栏下拉框。"""
        if not hasattr(self, 'group_combo'):
            return
        prev_data = self.group_combo.currentData()
        self.group_combo.blockSignals(True)
        self.group_combo.clear()
        self.group_combo.addItem('全部分组', '')
        self.group_combo.addItem('★ 常用', '__favorites__')
        if self.parent_app:
            for g in getattr(self.parent_app, 'group_order', []):
                if g in self.parent_app.data:
                    self.group_combo.addItem(format_group_display(g, len(self.parent_app.data[g])), g)
                    self.group_combo.setItemData(self.group_combo.count() - 1, g, Qt.ItemDataRole.ToolTipRole)
        idx = self.group_combo.findData(prev_data)
        self.group_combo.setCurrentIndex(max(0, idx))
        self.group_combo.blockSignals(False)
        if self._orientation == '右侧':
            self._refresh_result_list()

    def _on_group_filter_changed(self):
        if self._orientation == '右侧':
            self._refresh_result_list()

    def _enforce_right_width(self):
        target = (
            self.parent_app.settings.get('dock_width', SETTINGS_DOCK_WIDTH_DEFAULT)
            if self.parent_app else SETTINGS_DOCK_WIDTH_DEFAULT
        )
        if self.width() != target:
            self.setMinimumWidth(target)
            self.setMaximumWidth(target)
            self.resize(target, self.height())

    def showEvent(self, event):
        super().showEvent(event)
        self._standby_hidden = False
        pos = self.parent_app.settings.get('dock_position', '底部') if self.parent_app else '底部'
        self.set_orientation(pos)
        if self._orientation == '右侧':
            self.refresh_groups()
        self.position_timer.start(100)
        self.update_position()

    def stop_dock(self):
        """真正关闭吸附（非进程过滤待机隐藏），停止所有后台定时器。"""
        self._standby_hidden = False
        self.position_timer.stop()
        self.search_timer.stop()
        self._flush_dock_width()
        if self.results_menu:
            self.results_menu.close()
            self.results_menu.deleteLater()
            self.results_menu = None
        self.search_edit.clear()
        self.result_list.clear()
        self.last_tracked_hwnd = self.last_tracked_focus_hwnd = None
        self.hide()

    def hideEvent(self, event):
        super().hideEvent(event)
        if not self._standby_hidden:
            self.position_timer.stop()
            self.search_edit.clear()
            self.result_list.clear()
            self.last_tracked_hwnd = self.last_tracked_focus_hwnd = None
        self.search_timer.stop()
        self._flush_dock_width()
        if self.results_menu:
            self.results_menu.close()
            self.results_menu.deleteLater()
            self.results_menu = None
        self._last_x = self._last_y = None
        self._resizing = False
        self.unsetCursor()

    def update_position(self):
        if not HAS_WIN32 or not win32gui:
            return
        try:
            hwnd = win32gui.GetForegroundWindow()
            if not hwnd or not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd):
                return
            if is_shell_surface_window(hwnd, win32gui):
                return
            if win32process.GetWindowThreadProcessId(hwnd)[1] == os.getpid():
                return

            settings = getattr(self.parent_app, 'settings', {}) if self.parent_app else {}
            filter_mode = settings.get('dock_filter_mode', 'all')
            if filter_mode != 'all' and not self.pin_btn.isChecked():
                proc_name = get_window_process_name(hwnd)
                if not matches_process_filter(proc_name, filter_mode, settings.get('dock_target_processes', [])):
                    if self.isVisible():
                        self._standby_hidden = True
                        self.hide()
                    return
            if self._standby_hidden:
                self._standby_hidden = False
                self.show()

            self.last_tracked_hwnd = hwnd
            self.last_tracked_focus_hwnd = get_focused_window(
                hwnd, win32gui, windll.user32
            )
            if self._orientation == '右侧' and self.pin_btn.isChecked():
                return

            rect = wintypes.RECT()
            DWMWA_EXTENDED_FRAME_BOUNDS = 9
            result = windll.dwmapi.DwmGetWindowAttribute(
                ctypes.c_void_p(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS,
                byref(rect), sizeof(rect)
            )
            if result != 0:
                wr = win32gui.GetWindowRect(hwnd)
                rect.left, rect.top, rect.right, rect.bottom = \
                    wr[0], wr[1], wr[2], wr[3]

            monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))
            screen = next((s for s in QApplication.screens()
                           if s.name().casefold() == monitor['Device'].casefold()), None)
            origin_x, origin_y = monitor['Monitor'][:2]
            if screen is None:
                # Qt 有时返回显示器型号而非 Win32 设备名。
                screen = QApplication.screenAt(QPoint(origin_x, origin_y)) or QApplication.primaryScreen()
            if screen is None:
                return
            # 只缩放相对目标显示器原点的距离，保留副屏的虚拟桌面坐标。
            scale = screen.devicePixelRatio()
            win_left = screen.geometry().x() + round((rect.left - origin_x) / scale)
            win_top = screen.geometry().y() + round((rect.top - origin_y) / scale)
            win_width = round((rect.right - rect.left) / scale)
            win_height = round((rect.bottom - rect.top) / scale)
            win_right = win_left + win_width
            win_bottom = win_top + win_height
            sg = screen.availableGeometry()

            if self._orientation == '右侧':
                self._enforce_right_width()
                w_size = self.width() or self.sizeHint().width()
                max_h = max(200, int(win_height - 20))
                max_h = min(max_h, sg.height() - 8)
                self.setMaximumHeight(max_h)
                h_size = self.height() or self.sizeHint().height()
                x = int(win_right) + 2
                y = int(win_top) + 5
            elif win_width > 100:
                w_size = min(win_width, sg.width())
                self.setFixedWidth(w_size)
                h_size = self.height() or self.sizeHint().height()
                x = int(win_left)
                y = int(win_bottom)
            else:
                return

            # 把 widget 约束在该屏的可用工作区（避开任务栏等）。
            if x + w_size > sg.right():
                x = sg.right() - w_size
            if x < sg.left():
                x = sg.left()
            if y + h_size > sg.bottom():
                y = sg.bottom() - h_size
            if y < sg.top():
                y = sg.top()

            if x != self._last_x or y != self._last_y:
                self._last_x = x
                self._last_y = y
                self.move(x, y)
        except Exception as e:
            # 多显示器坐标系敏感，吞异常会导致问题难定位，至少打个日志
            try:
                from utils import logger
                logger.error('update_position 失败: %s', e)
            except Exception:
                pass

    def on_search_text_changed(self, text):
        self.pending_search_text = text.strip().lower()
        self.search_timer.stop()
        if not self.isVisible():
            return
        if not self.pending_search_text:
            if self._orientation == '右侧':
                self._refresh_result_list()
            elif self.results_menu:
                self.results_menu.close()
            return
        self.search_timer.start(150)

    def _do_search(self):
        search_term = self.pending_search_text
        if not self.isVisible() or not search_term:
            return
        if self._orientation == '右侧':
            self._refresh_result_list()
        else:
            self._show_menu_results()

    def _collect_results(self, limit=None, *, group_filter=None):
        results = []
        if limit is not None and limit <= 0:
            return results
        favorites_only = (group_filter == '__favorites__')
        if group_filter and not favorites_only and not self.pending_search_text:
            groups = [group_filter]
        else:
            groups = self.parent_app.group_order
        for group_name in groups:
            if group_name not in self.parent_app.data:
                continue
            for i, entry in enumerate(self.parent_app.data[group_name]):
                if favorites_only and not (entry.get('pinned') or entry.get('use_count', 0) > 0):
                    continue
                plain_text_raw = extract_preview(entry.get('html_content', ''))
                if not entry_matches(entry, self.pending_search_text,
                                     plain=plain_text_raw):
                    continue
                tags_list = entry.get('tags', [])
                title = (entry.get('title', '') or '').strip()
                preview = truncate_preview(title if title else plain_text_raw, MENU_PREVIEW_LENGTH)
                results.append({'group': group_name, 'index': i, 'data': entry,
                                'preview': preview, 'plain': plain_text_raw, 'tags': tags_list})
                if limit is not None and not favorites_only and len(results) >= limit:
                    return results
        if favorites_only:
            results.sort(
                key=lambda r: (
                    bool(r['data'].get('pinned')),
                    int(r['data'].get('use_count', 0) or 0),
                    r['data'].get('last_used_at', ''),
                ),
                reverse=True,
            )
            if limit is not None:
                results = results[:limit]
        return results

    def _refresh_result_list(self):
        group_filter = self.group_combo.currentData() if hasattr(self, 'group_combo') else ''
        limit = 200 if (group_filter and not self.pending_search_text) else 50
        results = self._collect_results(limit, group_filter=group_filter)
        terms = split_search_terms(self.pending_search_text)
        show_group = bool(self.pending_search_text or not group_filter or group_filter == '__favorites__')
        self.result_list.blockSignals(True)
        self.result_list.clear()
        for row_idx, r in enumerate(results):
            entry = r['data']
            item = QListWidgetItem(
                make_entry_label(r['preview'], r['group'], r['tags'],
                                 show_group=show_group))
            item.setData(Qt.ItemDataRole.UserRole, r['index'])
            item.setData(Qt.ItemDataRole.UserRole + 1, r['group'])
            details = ([r['group']] if show_group else []) + [f'#{tag}' for tag in r['tags']]
            excerpt = search_match_excerpt(r['plain'], r['preview'], terms)
            if excerpt:
                details.insert(0, excerpt)
            item.setData(EntryDelegate.PREVIEW, r['preview'])
            item.setData(EntryDelegate.DETAILS, '  '.join(details))
            item.setData(EntryDelegate.COLOR, entry.get('color', ''))
            item.setData(EntryDelegate.PINNED, bool(entry.get('pinned', False)))
            item.setData(EntryDelegate.HIGHLIGHT_TERMS, terms)
            if row_idx < 9:
                item.setData(EntryDelegate.INDEX_PREFIX, f'{row_idx + 1}. ')
            item.setToolTip(entry.get('html_content', ''))
            self.result_list.addItem(item)
        self.result_list.blockSignals(False)
        self.scope_label.setText('常用话术搜索' if group_filter == '__favorites__' else '全部分组搜索')
        self.scope_label.setVisible(bool(self.pending_search_text))
        if self.pending_search_text:
            message = '没有匹配的话术'
        elif group_filter == '__favorites__':
            message = '暂无置顶或常用话术'
        else:
            message = '本组暂无话术' if group_filter else '暂无话术'
        self.empty_label.setText(message)
        self.empty_label.setVisible(not results)
        self.result_list.setVisible(bool(results))

    def _show_menu_results(self):
        results = self._collect_results(15)
        if not results:
            if self.results_menu:
                self.results_menu.close()
            return
        if self.results_menu:
            self.results_menu.close()
            self.results_menu.deleteLater()
        self.results_menu = QMenu(self)
        for r in results:
            action = self.results_menu.addAction(
                make_entry_label(r['preview'], r['group'], r['tags'],
                                 show_group=True))
            action.setData((r['group'], r['index'], r['data'].get('html_content', '')))
            action.triggered.connect(self._on_menu_selected)
        global_pos = self.mapToGlobal(QPoint(0, 0))
        menu_height = self.results_menu.sizeHint().height()
        self.results_menu.popup(QPoint(global_pos.x(), global_pos.y() - menu_height))
        self.results_menu.installEventFilter(self)
        QTimer.singleShot(0, self._focus_search_if_visible)

    def _focus_search_if_visible(self):
        if self.isVisible() and self.results_menu and self.results_menu.isVisible():
            self.search_edit.setFocus()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            mods = event.modifiers()
            if Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
                digit_idx = key - Qt.Key.Key_1
                if (mods & Qt.KeyboardModifier.AltModifier) or obj == self.result_list:
                    if digit_idx < self.result_list.count():
                        self._send_item(self.result_list.item(digit_idx))
                    return True
            if obj == self.result_list:
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    item = self.result_list.currentItem()
                    if item:
                        self._send_item(item)
                    return True
            elif obj == self.results_menu:
                if key not in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Return,
                               Qt.Key.Key_Enter, Qt.Key.Key_Escape, Qt.Key.Key_Tab):
                    self.search_edit.setFocus()
                    QApplication.sendEvent(self.search_edit, event)
                    return True
        return super().eventFilter(obj, event)

    def _on_item_clicked(self, item):
        if item:
            self._send_item(item)

    def _on_menu_selected(self):
        action = self.sender()
        if action:
            payload = action.data()
            if isinstance(payload, tuple) and len(payload) == 3:
                group, idx, html = payload
                if hasattr(self.parent_app, 'record_entry_usage'):
                    self.parent_app.record_entry_usage(group, idx)
            else:
                html = payload
            if html and self.last_tracked_hwnd:
                self.parent_app._do_paste_text(
                    html,
                    target_hwnd=self.last_tracked_hwnd,
                    target_focus_hwnd=self.last_tracked_focus_hwnd,
                )
            self.search_edit.clear()
            if self.results_menu:
                self.results_menu.close()
            self.search_edit.setFocus()

    def _send_item(self, item):
        idx = item.data(Qt.ItemDataRole.UserRole)
        group = item.data(Qt.ItemDataRole.UserRole + 1)
        entries = self.parent_app.data.get(group, [])
        if 0 <= idx < len(entries):
            html = entries[idx].get('html_content', '')
            if hasattr(self.parent_app, 'record_entry_usage'):
                self.parent_app.record_entry_usage(group, idx)
            if html and self.last_tracked_hwnd:
                self.parent_app._do_paste_text(
                    html,
                    target_hwnd=self.last_tracked_hwnd,
                    target_focus_hwnd=self.last_tracked_focus_hwnd,
                )
        self.search_edit.clear()
        self.search_edit.setFocus()

    def on_enter_pressed(self):
        if self._orientation == '右侧':
            item = self.result_list.currentItem()
            if item:
                self._send_item(item)
        elif self.results_menu and self.results_menu.isVisible():
            actions = self.results_menu.actions()
            if actions:
                actions[0].trigger()

    def mousePressEvent(self, event: QMouseEvent):
        if self._orientation == '右侧' and event.position().x() < 6:
            self._resizing = True
            self._resize_start_x = event.globalPosition().toPoint().x()
            self._resize_start_w = self.width()
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._resizing:
            dx = event.globalPosition().toPoint().x() - self._resize_start_x
            new_w = self._resize_start_w - dx
            if SETTINGS_DOCK_WIDTH_MIN <= new_w <= SETTINGS_DOCK_WIDTH_MAX:
                self.setMinimumWidth(new_w)
                self.setMaximumWidth(new_w)
                self.resize(new_w, self.height())
                self.updateGeometry()
                if self.parent_app:
                    self.parent_app.settings['dock_width'] = new_w
                    self._dirty_dock_width = new_w
                    self._dock_save_timer.start()
            event.accept()
        elif self._orientation == '右侧' and event.position().x() < 6:
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._resizing = False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._flush_dock_width()
        super().mouseReleaseEvent(event)

    def _flush_dock_width(self):
        self._dock_save_timer.stop()
        if self._dirty_dock_width is None or not self.parent_app:
            return
        self.parent_app.save_data()
        self._dirty_dock_width = None
