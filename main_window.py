import uuid

from PyQt6.QtCore import QTimer, QItemSelectionModel, QSignalBlocker, QSize, Qt
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton,
    QLabel, QInputDialog, QMessageBox, QSplitter, QMenu, QLineEdit, QApplication,
    QAbstractItemView, QDialog,
)
from PyQt6.QtGui import QIcon

from config import APP_WINDOW_TITLE, LIST_PREVIEW_LENGTH, SETTINGS_DOCK_POSITION_DEFAULT
from utils import logger
from services.search_service import (
    invalidate_entry_pinyin_cache, iter_matching_entries, split_search_terms,
)
from listeners.hotkey_listener import HotKeyListenerThread
from services.entry_management import (
    edit_selected_metadata, move_selected_rows, ordered_shortcuts, set_shortcut_order,
    transfer_entries,
)
from services.group_tree import format_group_display, group_sibling_positions
from services.stats_service import clear_usage_stats, record_daily_send, record_entry_usage
from widgets.search_input import SearchDelay, SearchWarmup
from widgets.app_ui import toolbar_icon
from widgets.entry_delegate import EntryDelegate, EntryListWidget, make_entry_list_item
from widgets.entry_actions import BatchEntryDialog, ShortcutOrderDialog
from widgets.stats_ai_dialogs import AIReplyDialog, UsageStatsDialog
from widgets.theme import SEARCH_HINT
from widgets.editor import RichHuashuEditDialog
from widgets.quick_select import QuickSelectPopup
from widgets.search_widget import FloatingSearchWidget
from widgets.title_bar import CustomTitleBar
from widgets.data_manager import DataManagerMixin
from widgets.paste_controller import PasteControllerMixin
from widgets.group_actions import GroupActionsMixin
from widgets.tray_controller import TrayControllerMixin
from widgets.settings_controller import SettingsControllerMixin


class KefuHelperApp(QMainWindow, DataManagerMixin, PasteControllerMixin,
                    GroupActionsMixin, TrayControllerMixin, SettingsControllerMixin):
    GROUP_ROLE = Qt.ItemDataRole.UserRole + 1       # 保存每个分组项对应的真实组名
    ENTRY_GROUP_ROLE = Qt.ItemDataRole.UserRole + 2  # 话术项所属分组（搜索/过滤时使用）

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint)
        self.data = {}
        self.group_order = []
        self.settings = {}
        self.hotkey_listener = None
        self.quick_popup = None
        self._ai_paste_target = None
        self.floating_search = None
        self._paste_target_hwnd = None
        self._paste_target_focus_hwnd = None
        self._paste_sequence_id = 0
        self._last_geometry_str = ''
        self._backup_timer = None

        self.init_ui()
        self.load_data()
        self.search_warmup = SearchWarmup(self)
        self.search_warmup.rebuild()
        self._apply_appearance()
        self._restore_geometry()
        self._setup_hotkey()
        self._setup_tray()
        self._apply_startup()
        self._apply_float_search()
        self._apply_backup_schedule()

    def init_ui(self):
        self.setWindowTitle(APP_WINDOW_TITLE)
        self.setMinimumSize(680, 540)

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.title_bar = CustomTitleBar(self)
        main_layout.addWidget(self.title_bar)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(8, 6, 8, 8)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        content_layout.addWidget(splitter)

        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 4, 0)

        self.group_list = QListWidget()
        self.group_list.currentRowChanged.connect(self.on_group_selected)
        self.group_list.itemDoubleClicked.connect(self.rename_group)
        self.group_list.setAcceptDrops(True)
        self.group_list.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.group_list.dropEvent = self._group_drop_event
        self.group_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.group_list.customContextMenuRequested.connect(self._show_group_context_menu)
        self.group_list.setAccessibleName('分组')
        left_layout.addWidget(self.group_list)

        group_btn_layout = QHBoxLayout()
        group_btn_layout.setSpacing(4)
        self.add_group_btn = self._tool_button(group_btn_layout, toolbar_icon('group'), '新建分组', self.add_group)
        self.del_group_btn = self._tool_button(group_btn_layout, '−', '删除分组', self.delete_group)
        self.group_up_btn = self._tool_button(group_btn_layout, '↑', '分组上移', lambda: self._move_group(-1))
        self.group_down_btn = self._tool_button(group_btn_layout, '↓', '分组下移', lambda: self._move_group(1))
        group_btn_layout.addStretch()
        left_layout.addLayout(group_btn_layout)
        left_panel.setMinimumWidth(left_layout.minimumSize().width())

        splitter.addWidget(left_panel)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(4, 0, 0, 0)

        search_row = QHBoxLayout()
        search_row.setSpacing(4)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(SEARCH_HINT)
        self.search_edit.setClearButtonEnabled(True)
        search_row.addWidget(self.search_edit, 1)
        self.favorite_filter_btn = QPushButton('★ 常用')
        self.favorite_filter_btn.setCheckable(True)
        self.favorite_filter_btn.setToolTip('只看置顶或使用过的话术（按常用度排序）')
        self.favorite_filter_btn.toggled.connect(lambda _: self.refresh_entry_list())
        search_row.addWidget(self.favorite_filter_btn)
        right_layout.addLayout(search_row)

        self.scope_label = QLabel()
        self.scope_label.setTextFormat(Qt.TextFormat.PlainText)
        self.scope_label.setObjectName('helperText')
        self.scope_label.setMinimumWidth(0)
        right_layout.addWidget(self.scope_label)

        self.entry_list = EntryListWidget()
        self.entry_list.setItemDelegate(EntryDelegate(self.entry_list))
        self._search_delay = SearchDelay(self.search_edit, self.entry_list, self._on_search_text_changed)
        self.entry_list.labelClicked.connect(self.search_edit.setText)
        self.entry_list.itemDoubleClicked.connect(self.edit_entry)
        self.entry_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.entry_list.setDragEnabled(True)
        self.entry_list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.entry_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.entry_list.customContextMenuRequested.connect(self._show_entry_context_menu)
        right_layout.addWidget(self.entry_list)
        self.empty_label = QLabel('先新建一个分组，再添加话术')
        self.empty_label.setObjectName("emptyState")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setWordWrap(True)
        right_layout.addWidget(self.empty_label, 1)
        self.entry_list.hide()

        entry_btn_layout = QHBoxLayout()
        entry_btn_layout.setSpacing(4)
        self.add_entry_btn = self._tool_button(entry_btn_layout, toolbar_icon('entry'), '新建话术', self.add_entry)
        self.add_entry_btn.setObjectName('primaryButton')
        self.del_entry_btn = self._tool_button(entry_btn_layout, '−', '删除选中话术', self.delete_selected_entries)
        self.move_up_btn = self._tool_button(entry_btn_layout, '↑', '上移同组选中话术', lambda: self._move_entry(-1))
        self.move_down_btn = self._tool_button(entry_btn_layout, '↓', '下移同组选中话术', lambda: self._move_entry(1))
        entry_btn_layout.addStretch()
        self.ai_btn = self._tool_button(entry_btn_layout, toolbar_icon('ai'), 'AI 辅助回复', self.open_ai_reply_dialog)
        # 设置入口（含导出/导入/清理）
        self.settings_btn = self._tool_button(entry_btn_layout, toolbar_icon('settings'), '设置', self.open_settings)
        right_layout.addLayout(entry_btn_layout)
        right_panel.setMinimumWidth(right_layout.minimumSize().width())

        splitter.addWidget(right_panel)
        self.main_splitter = splitter
        self.left_panel = left_panel
        self.right_panel = right_panel
        splitter.setSizes([200, 450])

        main_layout.addWidget(content)
        self.search_edit.setFocus()

        self.entry_list.itemSelectionChanged.connect(self._update_actions)
        self.entry_list.currentItemChanged.connect(self._update_actions)
        self._update_actions()

    @staticmethod
    def _tool_button(layout, content, name, callback):
        if isinstance(content, QIcon):
            button = QPushButton(content, '')
            button.setIconSize(QSize(18, 18))
        else:
            button = QPushButton(content)
        button.setMinimumSize(32, 28)
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def _update_actions(self):
        group_row = self.group_list.currentRow()
        self.del_group_btn.setEnabled(group_row >= 0)
        self.add_entry_btn.setEnabled(group_row >= 0)
        siblings, sibling_index = group_sibling_positions(self.group_order if group_row >= 0 else [],
                                                          self.get_current_group())
        self.group_up_btn.setEnabled(sibling_index > 0)
        self.group_down_btn.setEnabled(0 <= sibling_index < len(siblings) - 1)
        selected = self.entry_list.selectedItems()
        self.del_entry_btn.setEnabled(bool(selected))
        positions = self._selected_entry_positions()
        same_group = len(positions) == 1
        group, indices = next(iter(positions.items()), (None, set()))
        self.move_up_btn.setEnabled(same_group and min(indices) > 0)
        self.move_down_btn.setEnabled(same_group and max(indices) < len(self.data[group]) - 1)

    def _stop_listener(self, listener):
        if listener is None:
            return None
        try:
            listener.stop_listener()
            listener.wait(1000)
            listener.deleteLater()
        except Exception as e:
            logger.error('停止监听器出错: %s', e)
        return None

    def _setup_hotkey(self):
        self.hotkey_listener = self._stop_listener(self.hotkey_listener)

        self.hotkey_listener = HotKeyListenerThread(self.settings, self)
        self.hotkey_listener.hotkey_triggered.connect(self.on_hotkey_triggered)
        self.hotkey_listener.start()

    def on_hotkey_triggered(self):
        if QApplication.activeModalWidget():
            return
        if not self.quick_popup:
            self.quick_popup = QuickSelectPopup(self)
        self.quick_popup.show_at_cursor()

    def _toggle_dock(self):
        self._set_dock_enabled(not self._dock_is_enabled())

    def _dock_is_enabled(self):
        return self.settings.get('dock_enabled', False) and self.settings.get('floating_search_enabled', True)

    def _set_dock_enabled(self, enabled):
        if enabled == self._dock_is_enabled():
            return
        updated = {**self.settings, 'dock_enabled': enabled}
        if enabled:
            updated['floating_search_enabled'] = True
        if self._save_document(self.data, self.group_order, updated):
            self.apply_settings(self.settings, updated)

    def _apply_float_search(self):
        enabled = self._dock_is_enabled()
        self.dock_toggle_action.setText('退出吸附' if enabled else '启用吸附')
        if enabled:
            if not self.floating_search:
                self.floating_search = FloatingSearchWidget(self)
            self.floating_search.set_orientation(
                self.settings.get('dock_position', SETTINGS_DOCK_POSITION_DEFAULT))
            self.floating_search.show()
        else:
            if self.floating_search:
                self.floating_search.stop_dock()

    def stop_background_tasks(self):
        if getattr(self, '_paste_target_hwnd', None):
            self._finish_paste()
        self._flush_usage()
        if hasattr(self, 'search_warmup'):
            self.search_warmup.stop()
        if self.floating_search:
            self.floating_search.stop_dock()
        if self._backup_timer:
            self._backup_timer.stop()
        self.hotkey_listener = self._stop_listener(self.hotkey_listener)

    def closeEvent(self, event):
        self.save_data()
        self._save_geometry()
        self.hide()
        event.ignore()

    def _geometry_str(self):
        geo = self.geometry()
        return f'{geo.x()},{geo.y()},{geo.width()},{geo.height()}'

    def _save_geometry(self):
        geo_str = self._geometry_str()
        if geo_str == self.settings.get('window_geometry') or geo_str == self._last_geometry_str:
            self._last_geometry_str = geo_str
            return
        updated = {**self.settings, 'window_geometry': geo_str}
        if self._save_document(self.data, self.group_order, updated):
            self.settings = updated
            self._last_geometry_str = geo_str

    def _restore_geometry(self):
        geo_str = self.settings.get('window_geometry', '')
        self._last_geometry_str = geo_str
        if geo_str:
            try:
                parts = [int(x) for x in geo_str.split(',')]
                if len(parts) == 4:
                    from PyQt6.QtCore import QRect
                    self.setGeometry(QRect(parts[0], parts[1], parts[2], parts[3]))
                    self._last_geometry_str = self._geometry_str()
            except Exception:
                pass

    def _commit_groups(self, data, order=None):
        if order is None:
            order = self.group_order
        if not self._save_document(data, order, self.settings):
            return False
        self.data, self.group_order = data, order
        return True

    def refresh_group_list(self, selected_group=None):
        selected_group = selected_group or self.get_current_group()
        self.group_list.blockSignals(True)
        self.group_list.clear()
        selected_row = 0
        for group in self.group_order:
            if group in self.data:
                if group == selected_group:
                    selected_row = self.group_list.count()
                item = QListWidgetItem(format_group_display(group, len(self.data[group])))
                item.setData(self.GROUP_ROLE, group)
                item.setToolTip(group)
                self.group_list.addItem(item)
        self.group_list.setCurrentRow(selected_row)
        self.group_list.blockSignals(False)
        if getattr(self, 'floating_search', None):
            self.floating_search.refresh_groups()
        if getattr(self, 'quick_popup', None):
            self.quick_popup.refresh_shortcuts()
        self.on_group_selected()

    def get_current_group(self):
        item = self.group_list.currentItem()
        if item:
            return item.data(self.GROUP_ROLE)
        return None

    def on_group_selected(self):
        self.refresh_entry_list(self.search_edit.text().strip().lower())

    def refresh_entry_list(self, filter_text=None):
        if filter_text is None:
            filter_text = self.search_edit.text().strip().lower()
        favorites_only = bool(getattr(self, 'favorite_filter_btn', None) and self.favorite_filter_btn.isChecked())
        self.entry_list.blockSignals(True)
        self.entry_list.clear()
        current_group = self.get_current_group()
        groups = self.group_order if (filter_text or favorites_only) else [current_group]
        show_group = bool(filter_text or favorites_only)
        terms = split_search_terms(filter_text)
        for match in iter_matching_entries(self.data, groups, filter_text, favorites_only=favorites_only):
            self.entry_list.addItem(make_entry_list_item(
                match, terms, LIST_PREVIEW_LENGTH,
                group_role=self.ENTRY_GROUP_ROLE, show_group=show_group, show_usage=True,
            ))
        self.entry_list.blockSignals(False)
        count = self.entry_list.count()
        scope = '常用话术' if favorites_only else ('全部分组' if filter_text else current_group)
        summary = f'找到 {count} 条' if filter_text else f'{count} 条'
        self.scope_label.setText(f'{scope} · {summary}' if scope else '')
        self.scope_label.setToolTip(self.scope_label.text())
        self.scope_label.setVisible(bool(scope))
        empty = count == 0
        self.empty_label.setText(
            '暂无置顶或常用话术' if favorites_only and not filter_text else
            '没有找到匹配的话术' if filter_text else
            '点击下方编辑图标，添加第一条话术' if current_group else '先新建一个分组，再添加话术'
        )
        self.empty_label.setVisible(empty)
        self.entry_list.setVisible(not empty)
        self._update_actions()

    def _on_search_text_changed(self, text):
        self.refresh_entry_list(text.strip().lower())

    def add_entry(self):
        group = self.get_current_group()
        if not group:
            QMessageBox.warning(self, '提示', '请先选择分组')
            return
        self._edit_group_entry(group, None)

    def _select_entry(self, group, index):
        for row in range(self.entry_list.count()):
            item = self.entry_list.item(row)
            if item.data(self.ENTRY_GROUP_ROLE) == group and item.data(Qt.ItemDataRole.UserRole) == index:
                self.entry_list.setCurrentRow(row)
                self.entry_list.scrollToItem(item)
                return True
        return False

    def _clear_entry_filters(self):
        with QSignalBlocker(self.search_edit), QSignalBlocker(self.favorite_filter_btn):
            self.search_edit.clear()
            self.favorite_filter_btn.setChecked(False)

    def _locate_selected_entry(self):
        positions = self._selected_entry_positions()
        if sum(map(len, positions.values())) != 1:
            return
        group, indices = next(iter(positions.items()))
        for row in range(self.group_list.count()):
            group_item = self.group_list.item(row)
            if group_item.data(self.GROUP_ROLE) == group:
                self._clear_entry_filters()
                with QSignalBlocker(self.group_list):
                    self.group_list.setCurrentItem(group_item)
                self.group_list.scrollToItem(group_item)
                self.refresh_entry_list()
                self._select_entry(group, next(iter(indices)))
                self.entry_list.setFocus()
                return

    def _get_entry_group(self, item):
        if not item:
            return None
        group = item.data(self.ENTRY_GROUP_ROLE)
        if not group:
            group = self.get_current_group()
        return group

    def _selected_entry_positions(self):
        positions = {}
        for item in self.entry_list.selectedItems():
            group = self._get_entry_group(item)
            index = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(index, int) and 0 <= index < len(getattr(self, 'data', {}).get(group, ())):
                positions.setdefault(group, set()).add(index)
        return positions

    def _refresh_after_entry_update(self, positions, *, selected_group=None):
        self.refresh_group_list(selected_group)
        with QSignalBlocker(self.entry_list):
            first = None
            for row in range(self.entry_list.count()):
                item = self.entry_list.item(row)
                if item.data(Qt.ItemDataRole.UserRole) in positions.get(self._get_entry_group(item), ()):
                    item.setSelected(True)
                    if first is None:
                        first = item
            if first is not None:
                self.entry_list.setCurrentItem(first, QItemSelectionModel.SelectionFlag.NoUpdate)
                self.entry_list.scrollToItem(first)
        self._update_actions()

    def _show_entry_context_menu(self, pos):
        item = self.entry_list.itemAt(pos)
        if item is not None:
            if item.isSelected():
                self.entry_list.setCurrentItem(item, QItemSelectionModel.SelectionFlag.NoUpdate)
            else:
                self.entry_list.setCurrentItem(item)
        self._entry_actions_menu(self.entry_list.mapToGlobal(pos))

    def _entry_actions_menu(self, pos):
        positions = self._selected_entry_positions()
        selected = [(group, index) for group, indices in positions.items() for index in sorted(indices)]
        menu = QMenu(self)
        if self.search_edit.text().strip() or self.favorite_filter_btn.isChecked():
            locate = menu.addAction('定位到原分组', self._locate_selected_entry)
            locate.setEnabled(len(selected) == 1)
        edit = menu.addAction('编辑话术…', lambda: self._edit_group_entry(*selected[0]))
        edit.setEnabled(len(selected) == 1)
        menu.addSeparator()
        move = menu.addAction('移动到分组…', lambda: self._choose_entry_destination(copy_entries=False))
        move.setEnabled(bool(selected) and (len(positions) > 1 or len(self.group_order) > 1))
        copy = menu.addAction('复制到分组…', lambda: self._choose_entry_destination(copy_entries=True))
        copy.setEnabled(bool(selected))
        batch = menu.addAction('批量编辑颜色和标签…', self._edit_selected_entries)
        batch.setEnabled(bool(selected))
        menu.addSeparator()
        add = menu.addAction('加入快捷短语栏', self._add_selected_shortcuts)
        add.setEnabled(any('shortcut_order' not in self.data[group][index] for group, index in selected))
        manage = menu.addAction('管理快捷短语…', self._manage_shortcuts)
        manage.setEnabled(bool(ordered_shortcuts(self.data, self.group_order)))
        menu.exec(pos)

    def _choose_entry_destination(self, *, copy_entries):
        positions = self._selected_entry_positions()
        if not positions:
            return
        groups = [group for group in self.group_order if group in self.data]
        if not copy_entries and len(positions) == 1:
            groups = [group for group in groups if group not in positions]
        if not groups:
            return
        verb = '复制' if copy_entries else '移动'
        count = sum(map(len, positions.values()))
        label = f'为选中的 {count} 条话术选择目标分组'
        if not copy_entries and len(positions) > 1:
            label += '\n已在目标分组的话术会保留原位。'
        default = next((row for row, group in enumerate(groups) if group not in positions), 0)
        target, accepted = QInputDialog.getItem(self, f'{verb}话术', label, groups, default, False)
        if not accepted:
            return
        indices = self._save_entry_transfer(positions, target, copy_entries=copy_entries)
        if indices is None:
            return
        self._clear_entry_filters()
        self._refresh_after_entry_update({target: indices}, selected_group=target)
        self.group_list.scrollToItem(self.group_list.currentItem())
        self.entry_list.setFocus()
        self.statusBar().showMessage(f'已{verb} {len(indices)} 条话术到「{target}」', 4500)

    def _save_entry_transfer(self, positions, target, *, copy_entries):
        try:
            result = transfer_entries(self.data, self.group_order, positions, target, copy_entries=copy_entries)
        except ValueError as error:
            QMessageBox.warning(self, '无法整理话术', str(error))
            return None
        if result is not None:
            data, indices = result
            if self._snapshot_before_batch() and self._commit_groups(data):
                return indices
        return None

    def _edit_selected_entries(self):
        positions = self._selected_entry_positions()
        if not positions:
            return
        dialog = BatchEntryDialog(sum(map(len, positions.values())), self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        color, tags = dialog.changes()
        dialog.deleteLater()
        if not accepted or (color is None and not tags):
            return
        data = edit_selected_metadata(self.data, positions, color, tags)
        if data != self.data and self._snapshot_before_batch() and self._commit_groups(data):
            self._refresh_after_entry_update(positions)

    def _snapshot_before_batch(self):
        if self._create_pre_action_snapshot():
            return True
        QMessageBox.warning(self, '无法整理话术', '操作前快照创建失败。')
        return False

    def _add_selected_shortcuts(self):
        positions = self._selected_entry_positions()
        shortcuts = ordered_shortcuts(self.data, self.group_order)
        order = [(group, index) for group, index, _ in shortcuts]
        additions = [
            (group, index) for group in self.group_order for index in sorted(positions.get(group, ()))
            if 'shortcut_order' not in self.data[group][index]
        ]
        if additions:
            self._save_shortcut_order(shortcuts, [*order, *additions])

    def _manage_shortcuts(self):
        shortcuts = ordered_shortcuts(self.data, self.group_order)
        if not shortcuts:
            return
        dialog = ShortcutOrderDialog(shortcuts, self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        order = dialog.positions()
        dialog.deleteLater()
        if accepted and order != [(group, index) for group, index, _ in shortcuts]:
            self._save_shortcut_order(shortcuts, order)

    def _save_shortcut_order(self, shortcuts, order):
        positions = self._selected_entry_positions()
        data = set_shortcut_order(self.data, shortcuts, order)
        if self._commit_groups(data):
            self._refresh_after_entry_update(positions)

    def edit_entry(self):
        item = self.entry_list.currentItem()
        if not item:
            QMessageBox.warning(self, '提示', '请先选择话术')
            return
        group = self._get_entry_group(item)
        if not group or group not in self.data:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        entries = self.data.get(group, [])
        if idx < 0 or idx >= len(entries):
            return
        self._edit_group_entry(group, idx)

    def _edit_group_entry(self, group, index):
        original = {} if index is None else self.data[group][index]
        dialog = RichHuashuEditDialog(
            html_content=original.get('html_content', ''),
            tags=original.get('tags', []),
            parent=self,
            title=original.get('title', ''),
            color=original.get('color', ''),
            pinned=original.get('pinned', False),
        )
        while dialog.exec() == RichHuashuEditDialog.DialogCode.Accepted:
            entry = {
                **original,
                'id': original.get('id') or uuid.uuid4().hex,
                'html_content': dialog.get_html_content(),
                'tags': dialog.get_tags(),
                'title': dialog.get_title() if hasattr(dialog, 'get_title') else original.get('title', ''),
                'color': dialog.get_color() if hasattr(dialog, 'get_color') else original.get('color', ''),
                'pinned': dialog.is_pinned() if hasattr(dialog, 'is_pinned') else original.get('pinned', False),
            }
            invalidate_entry_pinyin_cache(entry)
            entries = self.data[group].copy()
            target = len(entries) if index is None else index
            if index is None:
                entries.append(entry)
            else:
                entries[index] = entry
            if self._commit_groups({**self.data, group: entries}):
                self.refresh_group_list()
                if not self._select_entry(group, target):
                    self.statusBar().showMessage(f'已保存到「{group}」，当前搜索条件未匹配该话术', 4500)
                return

    def record_entry_usage(self, group, index):
        entries = self.data.get(group)
        if not entries or index < 0 or index >= len(entries):
            return
        record_entry_usage(entries[index])
        if isinstance(self.settings, dict):
            record_daily_send(self.settings)
        if not getattr(self, '_data_write_blocked', False):
            if not hasattr(self, '_usage_timer'):
                self._usage_timer = QTimer(self)
                self._usage_timer.setSingleShot(True)
                self._usage_timer.timeout.connect(self._flush_usage)
            self._usage_dirty = True
            if not self._usage_timer.isActive():
                self._usage_timer.start(4000)
        if getattr(self, 'favorite_filter_btn', None) and self.favorite_filter_btn.isChecked():
            self.refresh_entry_list()

    def _flush_usage(self):
        if not getattr(self, '_usage_dirty', False):
            return True
        return self.save_data()

    def open_usage_stats_dialog(self, parent=None):
        def _clear():
            clear_usage_stats(self.data, self.settings)
            if not getattr(self, '_data_write_blocked', False):
                self._save_document(self.data, self.group_order, self.settings)
            self.refresh_entry_list()

        dialog = UsageStatsDialog(
            self.data, self.group_order, self.settings,
            on_clear=_clear, parent=parent or self,
        )
        dialog.exec()
        dialog.deleteLater()

    def open_ai_reply_dialog(self, *, parent=None):
        target_hwnd = getattr(self.floating_search, 'last_tracked_hwnd', None)
        target_focus = getattr(self.floating_search, 'last_tracked_focus_hwnd', None)

        def save_prompt(fields):
            updated = {**self.settings, **fields}
            if not self._save_document(self.data, self.group_order, updated):
                return False
            self.settings = updated
            return True

        dialog = AIReplyDialog(
            self.settings,
            on_save_prompt=save_prompt,
            on_paste_text=self._do_paste_text,
            target_hwnd=target_hwnd,
            target_focus_hwnd=target_focus,
            remembered_target=self._ai_paste_target,
            parent=parent or self,
        )
        dialog.exec()
        self._ai_paste_target = dialog.remembered_target
        dialog.deleteLater()

    def delete_selected_entries(self):
        deletions = self._selected_entry_positions()
        if not deletions:
            return
        count = sum(map(len, deletions.values()))
        msg = '确定要删除该话术吗？' if count == 1 else f'确定要删除选中的 {count} 条话术吗？'
        confirm = QMessageBox.question(
            self, '确认删除', msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        data = self.data.copy()
        for group, indices in deletions.items():
            data[group] = [entry for i, entry in enumerate(self.data[group]) if i not in indices]
        if self._commit_groups(data):
            self.refresh_group_list()

    def _group_drop_event(self, event):
        target_item = self.group_list.itemAt(event.position().toPoint())
        if event.source() != self.entry_list or not target_item:
            event.ignore()
            return
        target = target_item.data(self.GROUP_ROLE)
        if target not in self.data:
            event.ignore()
            return
        positions = self._selected_entry_positions()
        if self._save_entry_transfer(positions, target, copy_entries=False) is None:
            event.ignore()
            return
        self.refresh_group_list()
        event.accept()

    def _move_entry(self, offset):
        positions = self._selected_entry_positions()
        if len(positions) != 1:
            return
        group, indices = next(iter(positions.items()))
        updated = move_selected_rows(self.data[group], indices, offset)
        if updated is None or (len(indices) > 1 and not self._snapshot_before_batch()):
            return
        entries, moved = updated
        if self._commit_groups({**self.data, group: entries}):
            self._refresh_after_entry_update({group: set(moved)})
