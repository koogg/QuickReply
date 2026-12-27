from PyQt6.QtCore import Qt, QTimer, QEvent, QSize
from PyQt6.QtGui import QColor, QMouseEvent, QPainter
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QApplication, QComboBox, QPushButton, QLabel,
    QMessageBox,
)
from widgets.app_ui import toolbar_icon
from widgets.dock_apps import choose_open_app
from config import SETTINGS_DOCK_HEIGHT_MIN, SETTINGS_DOCK_POSITION_DEFAULT, SETTINGS_DOCK_WIDTH_MIN
from widgets.entry_delegate import EntryDelegate, EntryListWidget
from widgets.entry_actions import ShortcutBar
from widgets.theme import SEARCH_HINT, current_theme_colors
from services.group_tree import format_group_display
from services.process_matcher import dock_targets, get_window_process_name, matches_process_filter
from widgets.dock_tracker import DockTrackerMixin
from widgets.dock_geometry import DockGeometryMixin, resized_rect
from widgets.dock_results import DockResultsMixin


class FloatingSearchWidget(QWidget, DockTrackerMixin, DockGeometryMixin, DockResultsMixin):
    RESIZE_MARGIN = 7

    def __init__(self, parent_app=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowIcon(toolbar_icon('search'))
        self.parent_app = parent_app
        self._clear_target()
        self._filter_cache = None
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
            self.result_list, numbered=True, trailing_width=button_width,
        ))
        self.result_list.clicked.connect(self._send_item)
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
        self.result_list.search_task.stop()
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
            self._close_results_menu()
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

    def showEvent(self, event):
        super().showEvent(event)
        if self._standby_hidden:
            if self._orientation == '右侧' and self.pending_search_text:
                self._refresh_result_list()
            return
        settings = self.parent_app.settings if self.parent_app else {}
        pos = settings.get('dock_position', SETTINGS_DOCK_POSITION_DEFAULT)
        refresh = self._orientation == pos == '右侧'
        self.set_orientation(pos)
        if refresh:
            self.refresh_groups()
        self.position_timer.start(self.TRACK_MS)
        self.update_position()

    def stop_dock(self):
        """真正关闭吸附（非进程过滤待机隐藏），停止所有后台定时器。"""
        self._standby_hidden = False
        if self.isVisible():
            self.hide()  # hideEvent 清理正在显示的面板
        else:
            self._reset_tracking()
            self.search_timer.stop()
            self._close_results_menu()

    def _reset_tracking(self):
        self.position_timer.stop()
        self._clear_target()
        self._filter_cache = None
        self.search_edit.clear()
        self.result_list.clear()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._foreground_target = None
        self.result_list.search_task.stop()
        if self._move_offset is not None:
            self._move_offset = None
            self.move_handle.setCursor(Qt.CursorShape.OpenHandCursor)
        self._hide_result_send_button()
        if not self._standby_hidden:
            self._reset_tracking()
        self.search_timer.stop()
        self._close_results_menu()
        self._resize_origin = None
        self.unsetCursor()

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
            if self.search_timer.isActive() and (key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                                                  or mods & Qt.KeyboardModifier.AltModifier):
                self.search_timer.stop()
                self._do_search()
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
            rect = resized_rect(original, bounds, horizontal, bottom, delta)
            self.setFixedSize(rect.size())
            self.setGeometry(rect)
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
