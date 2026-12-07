import os
from itertools import islice

from PyQt6.QtCore import Qt, QTimer, QPoint, QEvent, QRect, QSize
from PyQt6.QtGui import QColor, QMouseEvent, QPainter
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QMenu,
    QApplication, QComboBox, QPushButton, QLabel, QMessageBox
)

from widgets.app_ui import toolbar_icon
from widgets.dock_apps import choose_open_app
from config import (
    MENU_PREVIEW_LENGTH, SETTINGS_DOCK_HEIGHT_DEFAULT, SETTINGS_DOCK_HEIGHT_MIN,
    SETTINGS_DOCK_HEIGHT_MAX, SETTINGS_DOCK_POSITION_DEFAULT,
    SETTINGS_DOCK_WIDTH_DEFAULT, SETTINGS_DOCK_WIDTH_MAX,
    SETTINGS_DOCK_WIDTH_MIN,
)
from utils import get_entry_preview, iter_matching_entries, make_entry_label, split_search_terms
from widgets.entry_delegate import EntryDelegate, EntryListWidget, make_entry_list_item
from widgets.entry_actions import ShortcutBar
from widgets.theme import SEARCH_HINT, current_theme_colors
from services.group_tree import format_group_display
from services.process_matcher import dock_targets, get_window_process_name, matches_process_filter
from services.window_filters import is_shell_surface_window, is_visible_window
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
    RESIZE_MARGIN = 7

    def __init__(self, parent_app=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowIcon(toolbar_icon('search'))
        self.parent_app = parent_app
        self.last_tracked_hwnd = None
        self.last_tracked_focus_hwnd = None
        self._foreground_target = None
        self._orientation = None
        self._standby_hidden = False
        self._move_offset = None
        self.init_ui()

        self.position_timer = QTimer(self)
        self.position_timer.timeout.connect(self.update_position)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(self._do_search)
        self.pending_search_text = ''

    def refresh_theme_icons(self):
        icon = toolbar_icon('search')
        self.setWindowIcon(icon)
        self.search_action.setIcon(icon)
        self.add_app_btn.setIcon(toolbar_icon('dock-add-app'))
        self.ai_btn.setIcon(toolbar_icon('ai'))
        self.move_handle.setPixmap(toolbar_icon('dock-grip').pixmap(12, 12))
        self._update_pin_icon(self.pin_btn.isChecked())

    def _update_pin_icon(self, pinned):
        self.pin_btn.setIcon(toolbar_icon('dock-lock' if pinned else 'dock-unlock'))
        label = '已固定位置，点击解锁' if pinned else '未固定，点击固定当前位置'
        self.pin_btn.setToolTip(label)
        self.pin_btn.setAccessibleName(label)

    def _on_pin_changed(self, pinned):
        self._update_pin_icon(pinned)
        self.move_handle.setCursor(Qt.CursorShape.ArrowCursor if pinned else Qt.CursorShape.OpenHandCursor)
        self.move_handle.setToolTip('请先解锁再拖动' if pinned else '按住并拖动吸附窗口')
        if not pinned:
            self._manual_position = True

    def init_ui(self):

        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(0)

        self.right_header_widget = QWidget(self)
        header_layout = QHBoxLayout(self.right_header_widget)
        header_layout.setContentsMargins(2, 4, 2, 2)
        header_layout.setSpacing(3)
        self.move_handle = QLabel(self.right_header_widget)
        self.move_handle.setPixmap(toolbar_icon('dock-grip').pixmap(12, 12))
        self.move_handle.setFixedWidth(12)
        self.move_handle.setAccessibleName('拖动吸附窗口')
        self.move_handle.installEventFilter(self)
        header_layout.addWidget(self.move_handle)
        self.group_combo = QComboBox(self.right_header_widget)
        self.group_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.group_combo.setMinimumContentsLength(1)
        self.group_combo.setMinimumWidth(24)
        self.group_combo.currentIndexChanged.connect(self._on_group_filter_changed)
        header_layout.addWidget(self.group_combo, 1)
        self.add_app_btn = QPushButton(toolbar_icon('dock-add-app'), '', self.right_header_widget)
        self.add_app_btn.setFixedSize(26, 24)
        self.add_app_btn.setIconSize(QSize(16, 16))
        self.add_app_btn.setAccessibleName('加入自定义应用')
        self.add_app_btn.setToolTip('加入自定义应用')
        self.add_app_btn.setEnabled(callable(getattr(self.parent_app, '_save_document', None)))
        self.add_app_btn.clicked.connect(self._add_dock_app)
        header_layout.addWidget(self.add_app_btn)
        self.ai_btn = QPushButton(toolbar_icon('ai'), '', self.right_header_widget)
        self.ai_btn.setFixedSize(26, 24)
        self.ai_btn.setIconSize(QSize(16, 16))
        self.ai_btn.setAccessibleName('AI 辅助回复')
        self.ai_btn.setToolTip('AI 辅助回复')
        open_ai_reply = getattr(self.parent_app, 'open_ai_reply_dialog', None)
        if callable(open_ai_reply):
            self.ai_btn.clicked.connect(lambda: open_ai_reply(parent=self))
        else:
            self.ai_btn.setEnabled(False)
        header_layout.addWidget(self.ai_btn)
        self.pin_btn = QPushButton(self.right_header_widget)
        self.pin_btn.setObjectName('dockPinButton')
        self.pin_btn.setCheckable(True)
        self.pin_btn.setFixedSize(26, 24)
        self.pin_btn.setIconSize(QSize(16, 16))
        self.pin_btn.toggled.connect(self._on_pin_changed)
        self._on_pin_changed(False)
        self._manual_position = False
        header_layout.addWidget(self.pin_btn)
        self.right_header_widget.hide()
        self.main_layout.addWidget(self.right_header_widget)

        self.search_edit = QLineEdit(self)
        self.search_action = self.search_edit.addAction(toolbar_icon('search'), QLineEdit.ActionPosition.LeadingPosition)
        self.search_edit.setPlaceholderText(SEARCH_HINT)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self.on_enter_pressed)
        self.search_edit.textChanged.connect(self.on_search_text_changed)
        self.main_layout.addWidget(self.search_edit)
        self.shortcut_bar = ShortcutBar(self._send_position, self)
        self.main_layout.addWidget(self.shortcut_bar)

        self.result_hint = QLabel('点话术填入 · 点「发送」直发', self)
        self.result_hint.setObjectName('helperText')
        self.result_hint.setContentsMargins(6, 2, 4, 2)
        self.result_hint.hide()
        self.main_layout.addWidget(self.result_hint)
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
        self.result_list = EntryListWidget(self)
        self.result_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.result_list.setResizeMode(EntryListWidget.ResizeMode.Adjust)
        self.result_list.setAccessibleDescription('点击话术填入输入框，Ctrl+Enter 直接发送')
        self._result_viewport = self.result_list.viewport()
        self.direct_send_button = QPushButton('发送', self._result_viewport)
        self.direct_send_button.setObjectName('directSendButton')
        self.direct_send_button.setToolTip('填入聊天输入框并按回车发送（Ctrl+Enter）')
        self.direct_send_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.direct_send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        button_width = self.direct_send_button.fontMetrics().horizontalAdvance('发送') + 18
        self.direct_send_button.setFixedWidth(button_width)
        self.direct_send_button.hide()
        self._hovered_result = None
        self.direct_send_button.clicked.connect(self._send_hovered_result)
        self.result_list.setItemDelegate(EntryDelegate(
            self.result_list, numbered=True, trailing_width=button_width, fit_width=True,
        ))
        self.result_list.itemClicked.connect(self._send_item)
        self.result_list.labelClicked.connect(self.search_edit.setText)
        self._result_viewport.setMouseTracking(True)
        self._result_viewport.installEventFilter(self)
        self.result_list.verticalScrollBar().valueChanged.connect(self._hide_result_send_button)
        self.result_list.installEventFilter(self)
        self.result_list.hide()

        self.results_menu = None
        self._resize_origin = None
        self.search_edit.installEventFilter(self)
        self.setMouseTracking(True)

    def set_orientation(self, orientation):
        if self._orientation == orientation:
            if orientation == '右侧':
                self._apply_right_size()
            return
        self._orientation = orientation
        self._rebuild_layout()

    def _rebuild_layout(self):
        is_right = self._orientation == '右侧'
        if is_right:
            edge = self.RESIZE_MARGIN
            self.main_layout.setContentsMargins(edge, 0, edge, edge)
            self._apply_right_size()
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
            self.shortcut_bar.hide()
            self._hide_result_send_button()
            self.result_hint.hide()
            self.scope_label.hide()
            self.empty_label.hide()
            self.main_layout.setContentsMargins(0, 0, 0, 0)
            self.setFixedSize(max(200, self.width()), 30)
            self.search_edit.setFixedHeight(30)
            if self.main_layout.indexOf(self.result_list) != -1:
                self.main_layout.removeWidget(self.result_list)
            self.result_list.hide()

    def refresh_groups(self):
        """同步主窗口分组列表到右侧吸附栏下拉框。"""
        if not hasattr(self, 'group_combo'):
            return
        settings = getattr(self.parent_app, 'settings', {})
        prev_data = settings.get('dock_group_filter', '')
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
            if self.parent_app:
                self.shortcut_bar.refresh(self.parent_app.data, self.parent_app.group_order)
            self._refresh_result_list()

    def _on_group_filter_changed(self):
        if self._orientation == '右侧':
            group = self.group_combo.currentData()
            app = self.parent_app
            if group is not None and app is not None and group != app.settings.get('dock_group_filter', ''):
                updated = {**app.settings, 'dock_group_filter': group}
                save = getattr(app, '_save_document', None)
                if save is None or save(app.data, app.group_order, updated):
                    app.settings = updated
            self._refresh_result_list()

    def _add_dock_app(self):
        app = self.parent_app
        mode, targets = dock_targets(app.settings)
        process = choose_open_app(self, targets, get_window_process_name(self.last_tracked_hwnd))
        if process and not matches_process_filter(process, 'custom', targets):
            updated = {**app.settings, 'dock_filter_mode': mode, 'dock_target_processes': [*targets, process]}
            if app._save_document(app.data, app.group_order, updated):
                app.settings = updated
                QMessageBox.information(self, '已加入自定义应用', process)

    def _apply_right_size(self, *, target_height=None, screen_area=None):
        settings = self.parent_app.settings if self.parent_app else {}
        width = settings.get('dock_width', SETTINGS_DOCK_WIDTH_DEFAULT)
        height = settings.get('dock_height')
        if type(width) is not int:
            width = SETTINGS_DOCK_WIDTH_DEFAULT
        if type(height) is not int or height <= 0:
            height = target_height if target_height is not None else SETTINGS_DOCK_HEIGHT_DEFAULT
        width = min(SETTINGS_DOCK_WIDTH_MAX, max(SETTINGS_DOCK_WIDTH_MIN, width))
        height = min(SETTINGS_DOCK_HEIGHT_MAX, max(SETTINGS_DOCK_HEIGHT_MIN, height))
        if screen_area is None and self.screen():
            screen_area = self.screen().availableGeometry()
        if screen_area is not None:
            width = min(width, screen_area.width())
            height = min(height, screen_area.height())
        size = QSize(width, height)
        if size != self.size() or size != self.minimumSize() or size != self.maximumSize():
            self.setFixedSize(size)

    def showEvent(self, event):
        super().showEvent(event)
        if self._standby_hidden:
            return
        settings = self.parent_app.settings if self.parent_app else {}
        pos = settings.get('dock_position', SETTINGS_DOCK_POSITION_DEFAULT)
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
        self._hide_result_send_button()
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
        self._foreground_target = None
        if self._move_offset is not None:
            self._move_offset = None
            self.move_handle.setCursor(Qt.CursorShape.OpenHandCursor)
        self._hide_result_send_button()
        if not self._standby_hidden:
            self.position_timer.stop()
            self.search_edit.clear()
            self.result_list.clear()
            self.last_tracked_hwnd = self.last_tracked_focus_hwnd = None
        self.search_timer.stop()
        if self.results_menu:
            self.results_menu.close()
            self.results_menu.deleteLater()
            self.results_menu = None
        self._resize_origin = None
        self.unsetCursor()

    def update_position(self):
        if not HAS_WIN32 or not win32gui:
            return
        try:
            tracked = self.last_tracked_hwnd
            pinned = self._orientation == '右侧' and self.pin_btn.isChecked()
            if tracked and not is_visible_window(tracked, win32gui):
                self.last_tracked_hwnd = self.last_tracked_focus_hwnd = None
                if not pinned:
                    self._hide_until_target()
            if self._resize_origin or self._move_offset is not None:
                return
            if QApplication.activeModalWidget() is not None:
                self._foreground_target = None
                return
            hwnd = win32gui.GetForegroundWindow()
            if (not is_visible_window(hwnd, win32gui)
                    or is_shell_surface_window(hwnd, win32gui)
                    or win32process.GetWindowThreadProcessId(hwnd)[1] == os.getpid()):
                self._foreground_target = None
                if self._standby_hidden:
                    self._hide_until_target()
                return

            settings = getattr(self.parent_app, 'settings', {}) if self.parent_app else {}
            filter_mode, targets = dock_targets(settings)
            if filter_mode == 'custom':
                proc_name = get_window_process_name(hwnd)
                if not matches_process_filter(proc_name, filter_mode, targets):
                    if pinned:
                        self.last_tracked_hwnd = self.last_tracked_focus_hwnd = None
                        self._foreground_target = None
                    else:
                        self._hide_until_target()
                    return

            if hwnd != tracked:
                self._manual_position = False
            self.last_tracked_hwnd = hwnd
            self.last_tracked_focus_hwnd = get_focused_window(hwnd, win32gui, windll.user32)
            if self._standby_hidden:
                self.show()
                self._standby_hidden = False
            if hwnd != self._foreground_target:
                self._foreground_target = hwnd
                self.raise_()
            if self._orientation == '右侧' and (pinned or self._manual_position):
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
                self._apply_right_size(target_height=win_height - 20, screen_area=sg)
                w_size, h_size = self.width(), self.height()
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
            x = max(sg.left(), min(x, sg.right() + 1 - w_size))
            y = max(sg.top(), min(y, sg.bottom() + 1 - h_size))
            if self.pos() != QPoint(x, y):
                self.move(x, y)
        except Exception as e:
            # 多显示器坐标系敏感，吞异常会导致问题难定位，至少打个日志
            try:
                from utils import logger
                logger.error('update_position 失败: %s', e)
            except Exception:
                pass

    def _hide_until_target(self):
        self._foreground_target = None
        if self.isVisible():
            self._standby_hidden = True
            self.hide()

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
        if self.parent_app is None or (limit is not None and limit <= 0):
            return []
        favorites_only = group_filter == '__favorites__'
        if group_filter and not favorites_only and not self.pending_search_text:
            groups = [group_filter]
        else:
            groups = self.parent_app.group_order
        matches = iter_matching_entries(self.parent_app.data, groups, self.pending_search_text,
                                        favorites_only=favorites_only)
        return list(islice(matches, limit))

    def _refresh_result_list(self):
        group_filter = self.group_combo.currentData() if hasattr(self, 'group_combo') else ''
        limit = 200 if (group_filter and not self.pending_search_text) else 50
        results = self._collect_results(limit, group_filter=group_filter)
        terms = split_search_terms(self.pending_search_text)
        show_group = bool(self.pending_search_text or not group_filter or group_filter == '__favorites__')
        self._hide_result_send_button()
        self.result_list.blockSignals(True)
        self.result_list.clear()
        for row, match in enumerate(results):
            self.result_list.addItem(make_entry_list_item(
                match, terms, MENU_PREVIEW_LENGTH,
                group_role=Qt.ItemDataRole.UserRole + 1, show_group=show_group, row=row, tag_badges=True,
            ))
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
        self.result_hint.setVisible(bool(results))

    def _hide_result_send_button(self):
        if self._hovered_result is not None:
            self._hovered_result = None
            self.direct_send_button.hide()

    def _show_result_send_button(self, pos):
        item = self.result_list.itemAt(pos)
        if item is None:
            self._hide_result_send_button()
            return
        row = self.result_list.visualItemRect(item)
        visible_row = row.intersected(self._result_viewport.rect())
        width = self.direct_send_button.width()
        height = min(self.direct_send_button.sizeHint().height(), row.height() - 4)
        if visible_row.width() < width + 8 or visible_row.height() < height + 4:
            self._hide_result_send_button()
            return
        button_rect = QRect(visible_row.right() - width - 3,
                            visible_row.top() + (visible_row.height() - height) // 2, width, height)
        self._hovered_result = item
        self.direct_send_button.setGeometry(button_rect)
        self.direct_send_button.show()

    def _send_hovered_result(self):
        item = self._hovered_result
        self._hide_result_send_button()
        if item is not None:
            self._send_item(item, auto_enter=True)

    def _show_menu_results(self):
        results = self._collect_results(15)
        if self.results_menu:
            self.results_menu.close()
            self.results_menu.deleteLater()
        self.results_menu = QMenu(self)
        for group, index, entry, plain in results:
            preview = get_entry_preview(entry, MENU_PREVIEW_LENGTH, plain=plain)
            action = self.results_menu.addAction(
                make_entry_label(preview, group, entry.get('tags', []), show_group=True)
            )
            action.setData((group, index, entry.get('html_content', '')))
            action.triggered.connect(self._on_menu_selected)
        if not results:
            self.results_menu.addAction('没有匹配的话术').setEnabled(False)
        global_pos = self.mapToGlobal(QPoint(0, 0))
        menu_height = self.results_menu.sizeHint().height()
        self.results_menu.popup(QPoint(global_pos.x(), global_pos.y() - menu_height))
        self.results_menu.installEventFilter(self)
        QTimer.singleShot(0, self._focus_search_if_visible)

    def _focus_search_if_visible(self):
        if self.isVisible() and self.results_menu and self.results_menu.isVisible():
            self.search_edit.setFocus()

    def eventFilter(self, obj, event):
        if obj is getattr(self, 'move_handle', None) and self._handle_move_event(event):
            return True
        if obj is getattr(self, '_result_viewport', None):
            if (event.type() in (QEvent.Type.Enter, QEvent.Type.MouseMove)
                    and self._resize_origin is None
                    and self.testAttribute(Qt.WidgetAttribute.WA_SetCursor)):
                self.unsetCursor()
            if event.type() == QEvent.Type.MouseMove and not event.buttons():
                self._show_result_send_button(event.position().toPoint())
            elif event.type() in (QEvent.Type.Leave, QEvent.Type.Resize):
                self._hide_result_send_button()
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            mods = event.modifiers()
            if Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
                digit_idx = key - Qt.Key.Key_1
                if self._orientation == '右侧' and ((mods & Qt.KeyboardModifier.AltModifier) or obj == self.result_list):
                    if digit_idx < self.result_list.count():
                        self._send_item(self.result_list.item(digit_idx))
                    return True
            right_search = self._orientation == '右侧' and obj == self.search_edit
            modifiers = mods & ~Qt.KeyboardModifier.KeypadModifier
            direct_send = modifiers == Qt.KeyboardModifier.ControlModifier
            if (obj == self.result_list or (right_search and direct_send)) and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                item = self.result_list.currentItem()
                if item:
                    self._send_item(item, auto_enter=direct_send)
                return True
            elif obj == self.results_menu:
                if key not in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Return,
                               Qt.Key.Key_Enter, Qt.Key.Key_Escape, Qt.Key.Key_Tab):
                    self.search_edit.setFocus()
                    QApplication.sendEvent(self.search_edit, event)
                    return True
        return super().eventFilter(obj, event)

    def _handle_move_event(self, event):
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if self.pin_btn.isChecked():
                return False
            self._move_offset = event.globalPosition().toPoint() - self.pos()
            self.move_handle.setCursor(Qt.CursorShape.ClosedHandCursor)
            return True
        if self._move_offset is None:
            return False
        if kind == QEvent.Type.MouseMove:
            cursor = event.globalPosition().toPoint()
            position = cursor - self._move_offset
            screen = QApplication.screenAt(cursor) or self.screen()
            if screen:
                bounds = screen.availableGeometry()
                position.setX(max(bounds.left(), min(position.x(), bounds.right() + 1 - self.width())))
                position.setY(max(bounds.top(), min(position.y(), bounds.bottom() + 1 - self.height())))
            self.move(position)
            self._manual_position = True
            return True
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self._move_offset = None
            self.move_handle.setCursor(Qt.CursorShape.OpenHandCursor)
            return True
        return False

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

    def _send_item(self, item, *, auto_enter=False):
        self._send_position(item.data(Qt.ItemDataRole.UserRole + 1), item.data(Qt.ItemDataRole.UserRole),
                            auto_enter=auto_enter)

    def _send_position(self, group, idx, *, auto_enter=None):
        if not self.last_tracked_hwnd:
            return
        entries = self.parent_app.data.get(group, [])
        if 0 <= idx < len(entries):
            html = entries[idx].get('html_content', '')
            if hasattr(self.parent_app, 'record_entry_usage'):
                self.parent_app.record_entry_usage(group, idx)
            if html:
                paste_options = {} if auto_enter is None else {'auto_enter': auto_enter}
                self.parent_app._do_paste_text(
                    html,
                    target_hwnd=self.last_tracked_hwnd,
                    target_focus_hwnd=self.last_tracked_focus_hwnd,
                    **paste_options,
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
            if actions and actions[0].isEnabled():
                actions[0].trigger()

    def _resize_edges(self, point):
        if self._orientation != '右侧':
            return 0, False
        horizontal = -1 if point.x() < self.RESIZE_MARGIN else 0
        if point.x() >= self.width() - self.RESIZE_MARGIN:
            horizontal = 1
        return horizontal, point.y() >= self.height() - self.RESIZE_MARGIN

    def leaveEvent(self, event):
        if self._resize_origin is None:
            self.unsetCursor()
        super().leaveEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._orientation == '右侧':
            painter = QPainter(self)
            painter.setPen(QColor(current_theme_colors()['MUTED']))
            x = self.width() - 2
            y = self.height() - 2
            for length in (3, 6):
                painter.drawLine(1, y - length, 1 + length, y)
                painter.drawLine(x - length, y, x, y - length)
            painter.end()

    def mousePressEvent(self, event: QMouseEvent):
        horizontal, bottom = self._resize_edges(event.position())
        if event.button() == Qt.MouseButton.LeftButton and (horizontal or bottom):
            self._resize_origin = (horizontal, bottom, event.globalPosition().toPoint(), self.geometry())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._resize_origin:
            horizontal, bottom, start, original = self._resize_origin
            delta = event.globalPosition().toPoint() - start
            screen = self.screen()
            bounds = screen.availableGeometry() if screen else None
            width, height = original.width(), original.height()
            if horizontal:
                max_width = SETTINGS_DOCK_WIDTH_MAX
                if bounds:
                    room = (original.right() - bounds.left() + 1 if horizontal < 0
                            else bounds.right() - original.left() + 1)
                    max_width = min(max_width, max(1, room))
                width = min(max_width, max(SETTINGS_DOCK_WIDTH_MIN, width + horizontal * delta.x()))
            if bottom:
                max_height = SETTINGS_DOCK_HEIGHT_MAX
                if bounds:
                    max_height = min(max_height, max(1, bounds.bottom() - original.top() + 1))
                height = min(max_height, max(SETTINGS_DOCK_HEIGHT_MIN, height + delta.y()))
            x = original.right() + 1 - width if horizontal < 0 else original.left()
            self.setFixedSize(width, height)
            self.setGeometry(QRect(x, original.top(), width, height))
            event.accept()
            return
        horizontal, bottom = self._resize_edges(event.position())
        if horizontal and bottom:
            cursor = Qt.CursorShape.SizeBDiagCursor if horizontal < 0 else Qt.CursorShape.SizeFDiagCursor
        elif horizontal:
            cursor = Qt.CursorShape.SizeHorCursor
        elif bottom:
            cursor = Qt.CursorShape.SizeVerCursor
        else:
            cursor = None
        if cursor is None:
            self.unsetCursor()
        else:
            self.setCursor(cursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton and self._resize_origin:
            horizontal, bottom, _, original = self._resize_origin
            self._resize_origin = None
            self.unsetCursor()
            changes = {}
            if horizontal and self.width() != original.width():
                changes['dock_width'] = max(SETTINGS_DOCK_WIDTH_MIN, self.width())
            if bottom and self.height() != original.height():
                changes['dock_height'] = max(SETTINGS_DOCK_HEIGHT_MIN, self.height())
            if changes and self.parent_app:
                app = self.parent_app
                updated = {**app.settings, **changes}
                if app._save_document(app.data, app.group_order, updated):
                    app.settings = updated
                else:
                    self.setFixedSize(original.size())
                    self.setGeometry(original)
            event.accept()
            return
        super().mouseReleaseEvent(event)
