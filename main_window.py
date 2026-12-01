import os
import sys
import winreg

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QListWidget,
    QListWidgetItem, QPushButton, QLabel, QInputDialog,
    QMessageBox, QSplitter, QSystemTrayIcon, QMenu,
    QLineEdit, QApplication, QAbstractItemView
)
from PyQt6.QtGui import QAction, QIcon

from config import APP_AUTHOR, APP_NAME, APP_WINDOW_TITLE, LIST_PREVIEW_LENGTH
from utils import (
    extract_preview, truncate_preview, entry_matches, make_entry_label,
    invalidate_entry_pinyin_cache, logger
)
from listeners.hotkey_listener import HotKeyListenerThread
from widgets.app_ui import toolbar_icon
from widgets.entry_delegate import EntryDelegate
from widgets.theme import SEARCH_HINT
from widgets.editor import RichHuashuEditDialog
from widgets.quick_select import QuickSelectPopup
from widgets.search_widget import FloatingSearchWidget
from widgets.title_bar import CustomTitleBar
from widgets.settings_dialog import SettingsDialog
from widgets.data_manager import DataManagerMixin
from widgets.paste_controller import PasteControllerMixin


class KefuHelperApp(QMainWindow, DataManagerMixin, PasteControllerMixin):
    GROUP_ROLE = Qt.ItemDataRole.UserRole + 1       # 保存每个分组项对应的真实组名
    ENTRY_GROUP_ROLE = Qt.ItemDataRole.UserRole + 2  # 话术项所属分组（搜索/过滤时使用）

    def __init__(self):
        super().__init__(None, Qt.WindowType.FramelessWindowHint)
        self.data = {}
        self.group_order = []
        self.settings = {}
        self.hotkey_listener = None
        self.dock_hotkey_listener = None
        self.quick_popup = None
        self.floating_search = None
        self._paste_target_hwnd = None
        self._paste_target_focus_hwnd = None
        self._paste_sequence_id = 0
        self._last_geometry_str = ''
        self._backup_timer = None

        self.init_ui()
        self.load_data()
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

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(SEARCH_HINT)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_search_text_changed)
        right_layout.addWidget(self.search_edit)

        self.entry_list = QListWidget()
        self.entry_list.setItemDelegate(EntryDelegate(self.entry_list))
        self.entry_list.itemDoubleClicked.connect(self.edit_entry)
        self.entry_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.entry_list.setDragEnabled(True)
        self.entry_list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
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
        self.move_up_btn = self._tool_button(entry_btn_layout, '↑', '话术上移', lambda: self._move_entry(-1))
        self.move_down_btn = self._tool_button(entry_btn_layout, '↓', '话术下移', lambda: self._move_entry(1))
        entry_btn_layout.addStretch()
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
        self.group_up_btn.setEnabled(group_row > 0)
        self.group_down_btn.setEnabled(0 <= group_row < self.group_list.count() - 1)
        selected = self.entry_list.selectedItems()
        self.del_entry_btn.setEnabled(bool(selected))
        index, count = -1, 0
        if len(selected) == 1 and selected[0] == self.entry_list.currentItem():
            item = selected[0]
            index = item.data(Qt.ItemDataRole.UserRole)
            count = len(self.data.get(self._get_entry_group(item), []))
        self.move_up_btn.setEnabled(0 < index < count)
        self.move_down_btn.setEnabled(0 <= index < count - 1)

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
        self.dock_hotkey_listener = self._stop_listener(self.dock_hotkey_listener)

        self.hotkey_listener = HotKeyListenerThread(self.settings, self)
        self.hotkey_listener.hotkey_triggered.connect(self.on_hotkey_triggered)
        self.hotkey_listener.start()

        dock_hotkey = self.settings.get('dock_hotkey', '')
        if dock_hotkey:
            dock_settings = self.settings.copy()
            dock_settings['trigger_type'] = 'keyboard'
            dock_settings['trigger_key'] = dock_hotkey
            self.dock_hotkey_listener = HotKeyListenerThread(dock_settings, self)
            self.dock_hotkey_listener.hotkey_triggered.connect(self._toggle_dock_hotkey)
            self.dock_hotkey_listener.start()

    def on_hotkey_triggered(self):
        if not self.quick_popup:
            self.quick_popup = QuickSelectPopup(self)
        self.quick_popup.show_at_cursor()

    def _toggle_dock_hotkey(self):
        self._set_dock_enabled(not self.settings.get('dock_enabled', False))

    def _set_dock_enabled(self, enabled):
        if enabled == self.settings.get('dock_enabled', False):
            return
        updated = {**self.settings, 'dock_enabled': enabled}
        if self._save_document(self.data, self.group_order, updated):
            self.settings = updated
            self._apply_float_search()

    def _apply_float_search(self):
        self.exit_dock_action.setEnabled(self.settings.get('dock_enabled', False))
        enabled = self.settings.get('dock_enabled', False) and \
            self.settings.get('floating_search_enabled', True)
        if enabled:
            if not self.floating_search:
                self.floating_search = FloatingSearchWidget(self)
            self.floating_search.set_orientation(
                self.settings.get('dock_position', '底部'))
            self.floating_search.show()
            self.floating_search.raise_()
        else:
            if self.floating_search:
                self.floating_search.hide()

    def _setup_tray(self):
        self.tray_icon = QSystemTrayIcon(self.windowIcon(), self)
        self.tray_icon.setToolTip(APP_WINDOW_TITLE)
        tray_menu = QMenu(self)
        show_action = QAction('显示窗口', self)
        show_action.triggered.connect(self.show_and_raise)
        tray_menu.addAction(show_action)
        self.exit_dock_action = tray_menu.addAction('退出吸附')
        self.exit_dock_action.setEnabled(False)
        self.exit_dock_action.triggered.connect(lambda: self._set_dock_enabled(False))
        about_action = QAction(f'关于{APP_NAME}', self)
        about_action.triggered.connect(self.show_about)
        tray_menu.addAction(about_action)
        tray_menu.addSeparator()
        quit_action = QAction('退出程序', self)
        quit_action.triggered.connect(self.quit_app)
        tray_menu.addAction(quit_action)
        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self.on_tray_activated)
        self.tray_icon.show()

    def show_about(self):
        QMessageBox.about(self, f'关于{APP_NAME}', f'{APP_WINDOW_TITLE}\n\n作者 {APP_AUTHOR}')

    def show_and_raise(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_and_raise()

    def quit_app(self):
        QApplication.quit()

    def stop_background_tasks(self):
        if self.floating_search:
            self.floating_search.hide()
        if self._backup_timer:
            self._backup_timer.stop()
        self.hotkey_listener = self._stop_listener(self.hotkey_listener)
        self.dock_hotkey_listener = self._stop_listener(self.dock_hotkey_listener)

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
                item = QListWidgetItem(f'{group} ({len(self.data[group])})')
                item.setData(self.GROUP_ROLE, group)
                self.group_list.addItem(item)
        self.group_list.setCurrentRow(selected_row)
        self.group_list.blockSignals(False)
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
        self.entry_list.blockSignals(True)
        self.entry_list.clear()
        current_group = self.get_current_group()
        groups = self.group_order if filter_text else [current_group]
        for group in groups:
            if group not in self.data:
                continue
            for i, entry in enumerate(self.data[group]):
                html = entry.get('html_content', '')
                plain = extract_preview(html)
                if not entry_matches(entry, filter_text, plain=plain):
                    continue
                preview = truncate_preview(plain, LIST_PREVIEW_LENGTH)
                item = QListWidgetItem(make_entry_label(
                    preview,
                    group, entry.get('tags', []),
                    show_group=bool(filter_text),
                ))
                item.setData(Qt.ItemDataRole.UserRole, i)
                item.setData(self.ENTRY_GROUP_ROLE, group)
                details = ([group] if filter_text else []) + [f'#{tag}' for tag in entry.get('tags', [])]
                item.setData(EntryDelegate.PREVIEW, preview)
                item.setData(EntryDelegate.DETAILS, '  '.join(details))
                item.setToolTip(html)
                self.entry_list.addItem(item)
        self.entry_list.blockSignals(False)
        empty = self.entry_list.count() == 0
        self.empty_label.setText('没有找到匹配的话术' if filter_text else
                                 '点击下方编辑图标，添加第一条话术' if current_group else '先新建一个分组，再添加话术')
        self.empty_label.setVisible(empty)
        self.entry_list.setVisible(not empty)
        self._update_actions()

    def _on_search_text_changed(self, text):
        self.refresh_entry_list(text.strip().lower())

    def _group_name_dialog(self, old_name=None):
        dialog = QInputDialog(self)
        dialog.setWindowTitle('添加分组' if old_name is None else '重命名分组')
        dialog.setWindowIcon(toolbar_icon('group' if old_name is None else 'rename'))
        dialog.setLabelText('分组名称:' if old_name is None else '新名称:')
        dialog.setTextValue(old_name or '')
        accepted = dialog.exec() == QInputDialog.DialogCode.Accepted
        name = dialog.textValue()
        dialog.deleteLater()
        return name, accepted

    def add_group(self):
        name, ok = self._group_name_dialog()
        if ok and name.strip():
            name = name.strip()
            if name in self.data:
                QMessageBox.warning(self, '提示', '分组已存在')
                return
            if self._commit_groups({**self.data, name: []}, [*self.group_order, name]):
                self.refresh_group_list(name)

    def rename_group(self):
        old_name = self.get_current_group()
        if not old_name:
            return
        name, ok = self._group_name_dialog(old_name)
        if ok and name.strip():
            name = name.strip()
            if name != old_name and name in self.data:
                QMessageBox.warning(self, '提示', '分组已存在')
                return
            data = self.data.copy()
            data[name] = data.pop(old_name)
            order = [name if g == old_name else g for g in self.group_order]
            if self._commit_groups(data, order):
                self.refresh_group_list(name)

    def delete_group(self):
        group = self.get_current_group()
        if not group:
            return
        confirm = QMessageBox.question(
            self, '确认删除', f'确定要删除分组 "{group}" 及其所有话术吗？',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if confirm == QMessageBox.StandardButton.Yes:
            data = self.data.copy()
            del data[group]
            if self._commit_groups(data, [g for g in self.group_order if g != group]):
                self.refresh_group_list()

    def _move_group(self, offset):
        group = self.get_current_group()
        if group is None:
            return
        order = self.group_order.copy()
        idx = order.index(group)
        target = idx + offset
        if 0 <= target < len(order):
            order[idx], order[target] = order[target], order[idx]
            if self._commit_groups(self.data, order):
                self.refresh_group_list(group)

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
                return True
        return False

    def _get_entry_group(self, item):
        if not item:
            return None
        group = item.data(self.ENTRY_GROUP_ROLE)
        if not group:
            group = self.get_current_group()
        return group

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
            html_content=original.get('html_content', ''), tags=original.get('tags', []), parent=self
        )
        while dialog.exec() == RichHuashuEditDialog.DialogCode.Accepted:
            entry = {**original, 'html_content': dialog.get_html_content(), 'tags': dialog.get_tags()}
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

    def delete_selected_entries(self):
        items = self.entry_list.selectedItems()
        if not items:
            return
        count = len(items)
        msg = f'确定要删除选中的 {count} 个话术吗？'
        if count == 1:
            msg = '确定要删除该话术吗？'
        confirm = QMessageBox.question(
            self, '确认删除', msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        deletions = {}
        for item in items:
            group = self._get_entry_group(item)
            if not group:
                continue
            idx = item.data(Qt.ItemDataRole.UserRole)
            if group not in deletions:
                deletions[group] = []
            deletions[group].append(idx)
        data = self.data.copy()
        for group, indices in deletions.items():
            removed = set(indices)
            data[group] = [entry for i, entry in enumerate(data[group]) if i not in removed]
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
        selected = {}
        for item in self.entry_list.selectedItems():
            source = self._get_entry_group(item)
            if source != target:
                selected.setdefault(source, set()).add(item.data(Qt.ItemDataRole.UserRole))
        data = self.data.copy()
        moved = []
        for source in self.group_order:
            if source in selected:
                remaining = []
                for i, entry in enumerate(data[source]):
                    if i in selected[source]:
                        moved.append(entry)
                    else:
                        remaining.append(entry)
                data[source] = remaining
        if moved:
            data[target] = [*data[target], *moved]
            if self._commit_groups(data):
                self.refresh_group_list()
                event.accept()
                return
        event.ignore()

    def _move_entry(self, offset):
        item = self.entry_list.currentItem()
        group = self._get_entry_group(item)
        if group not in self.data:
            return
        index = item.data(Qt.ItemDataRole.UserRole)
        target = index + offset
        entries = self.data[group].copy()
        if 0 <= target < len(entries):
            entries[index], entries[target] = entries[target], entries[index]
            if self._commit_groups({**self.data, group: entries}):
                self.refresh_entry_list()
                self._select_entry(group, target)

    def open_settings(self):
        old_settings = dict(self.settings)
        dialog = SettingsDialog(self.settings, self, parent_app=self)
        if dialog.exec() == SettingsDialog.DialogCode.Accepted:
            updated = {**self.settings, **dialog.get_settings()}
            if not self._save_document(self.data, self.group_order, updated):
                return
            self.settings = updated
            hotkey_keys = ('trigger_type', 'trigger_key', 'double_key')
            dock_hotkey_keys = ('dock_hotkey',)
            float_keys = ('dock_enabled', 'dock_position', 'dock_width',
                          'floating_search_enabled')
            if any(old_settings.get(k) != self.settings.get(k) for k in hotkey_keys) or \
               any(old_settings.get(k) != self.settings.get(k) for k in dock_hotkey_keys):
                self._setup_hotkey()
            if any(old_settings.get(k) != self.settings.get(k) for k in float_keys):
                self._apply_float_search()
            if old_settings.get('startup_enabled') != self.settings.get('startup_enabled'):
                self._apply_startup()
            if any(old_settings.get(k) != self.settings.get(k)
                    for k in ('backup_enabled', 'backup_time', 'backup_keep')):
                self._apply_backup_schedule()

    def _apply_startup(self):
        enabled = self.settings.get('startup_enabled', False)
        app_name = 'QuickReply'
        key_path = r'Software\Microsoft\Windows\CurrentVersion\Run'
        try:
            if enabled:
                if getattr(sys, 'frozen', False):
                    target = f'"{sys.executable}"'
                else:
                    script = os.path.abspath(sys.argv[0])
                    target = f'"{sys.executable}" "{script}"'
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)
                winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, target)
                winreg.CloseKey(key)
            else:
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE)
                try:
                    winreg.DeleteValue(key, app_name)
                except FileNotFoundError:
                    pass
                winreg.CloseKey(key)
        except Exception as e:
            logger.error('开机启动设置失败: %s', e)
