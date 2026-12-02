import ctypes

from PyQt6.QtCore import Qt, QTimer, QEvent
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QSplitter, QListWidget,
    QListWidgetItem, QLineEdit, QLabel, QPushButton, QApplication
)

from widgets.app_ui import toolbar_icon
from config import MENU_PREVIEW_LENGTH
from services.group_tree import format_group_display
from widgets.entry_delegate import EntryDelegate
from widgets.theme import SEARCH_HINT
from utils import extract_preview, truncate_preview, entry_matches, make_entry_label, split_search_terms
from services.window_activation import get_focused_window


class QuickSelectPopup(QWidget):
    ENTRY_GROUP_ROLE = Qt.ItemDataRole.UserRole + 1

    def __init__(self, parent_app=None):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
        self.setWindowIcon(toolbar_icon('quick'))
        self.parent_app = parent_app
        self.target_hwnd = None
        self.target_focus_hwnd = None

        self.setMinimumSize(420, 320)
        self.setMaximumSize(500, 450)

        self._init_ui()
        self._load_data()

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        search_layout = QHBoxLayout()
        search_layout.setContentsMargins(6, 6, 6, 4)
        self.search_edit = QLineEdit()
        self.search_edit.addAction(toolbar_icon('quick'), QLineEdit.ActionPosition.LeadingPosition)
        self.search_edit.setPlaceholderText(SEARCH_HINT)
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_search)
        self._composing = False
        self.search_edit.installEventFilter(self)
        self.search_edit.returnPressed.connect(self._send_current)
        search_layout.addWidget(self.search_edit)
        self.favorite_btn = QPushButton('★')
        self.favorite_btn.setCheckable(True)
        self.favorite_btn.setFixedSize(26, 24)
        self.favorite_btn.setToolTip('只看置顶或常用话术')
        self.favorite_btn.toggled.connect(lambda _: self._on_search(self.search_edit.text()))
        search_layout.addWidget(self.favorite_btn)
        close_btn = QPushButton('×')
        close_btn.setFixedSize(24, 24)
        close_btn.clicked.connect(self.close)
        close_btn.setToolTip('关闭')
        search_layout.addWidget(close_btn)
        main_layout.addLayout(search_layout)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(1)
        splitter.setChildrenCollapsible(False)

        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(4, 0, 0, 4)
        left_layout.setSpacing(2)
        self.group_list = QListWidget()
        self.group_list.currentRowChanged.connect(self._on_group_changed)
        left_layout.addWidget(QLabel('分组'))
        left_layout.addWidget(self.group_list)
        left_panel.setMinimumWidth(100)
        splitter.addWidget(left_panel)

        right_panel = QWidget()
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(0, 0, 4, 4)
        right_layout.setSpacing(2)
        self.entry_list = QListWidget()
        self.entry_list.setItemDelegate(EntryDelegate(self.entry_list))
        self.entry_list.itemClicked.connect(self._send_entry)
        right_layout.addWidget(QLabel('话术'))
        self.entry_list.installEventFilter(self)
        right_layout.addWidget(self.entry_list)
        self.empty_label = QLabel('暂无话术')
        self.empty_label.setObjectName("emptyState")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        right_layout.addWidget(self.empty_label, 1)
        right_panel.setMinimumWidth(220)
        splitter.addWidget(right_panel)

        self.main_splitter = splitter
        self.left_panel = left_panel
        self.right_panel = right_panel
        splitter.setSizes([140, 280])
        main_layout.addWidget(splitter)

    def _load_data(self):
        self.group_list.blockSignals(True)
        self.group_list.clear()
        for g in self.parent_app.group_order:
            if g in self.parent_app.data and self.parent_app.data[g]:
                count = len(self.parent_app.data[g])
                item = QListWidgetItem(format_group_display(g, count))
                item.setData(Qt.ItemDataRole.UserRole, g)
                self.group_list.addItem(item)
        self.group_list.blockSignals(False)

        if self.group_list.count() > 0:
            self.group_list.setCurrentRow(0)
        else:
            self._refresh_entries()

    def _current_group(self):
        item = self.group_list.currentItem()
        if item:
            return item.data(Qt.ItemDataRole.UserRole)
        return None

    def _on_group_changed(self):
        self._refresh_entries(self.search_edit.text().strip().lower())

    def _refresh_entries(self, filter_text=''):
        self.entry_list.blockSignals(True)
        self.entry_list.clear()
        favorites_only = bool(getattr(self, 'favorite_btn', None) and self.favorite_btn.isChecked())
        if filter_text or favorites_only:
            groups = self.parent_app.group_order
        else:
            current_group = self._current_group()
            groups = [current_group] if current_group else []

        matched = []
        for group in groups:
            if group not in self.parent_app.data:
                continue
            for i, entry in enumerate(self.parent_app.data[group]):
                if favorites_only and not (entry.get('pinned') or entry.get('use_count', 0) > 0):
                    continue
                plain = extract_preview(entry.get('html_content', ''))
                if not entry_matches(entry, filter_text, plain=plain):
                    continue
                matched.append((group, i, entry, plain))

        if favorites_only:
            matched.sort(
                key=lambda item: (
                    bool(item[2].get('pinned')),
                    int(item[2].get('use_count', 0) or 0),
                    item[2].get('last_used_at', ''),
                ),
                reverse=True,
            )

        show_group = bool(filter_text or favorites_only)
        terms = split_search_terms(filter_text)
        for row_idx, (group, i, entry, plain) in enumerate(matched):
            title = (entry.get('title', '') or '').strip()
            preview = truncate_preview(title if title else plain, MENU_PREVIEW_LENGTH)
            tags = entry.get('tags', [])
            li = QListWidgetItem(
                make_entry_label(
                    preview,
                    group, tags, show_group=show_group
                )
            )
            li.setData(Qt.ItemDataRole.UserRole, i)
            li.setData(self.ENTRY_GROUP_ROLE, group)
            details = ([group] if show_group else []) + [f'#{tag}' for tag in tags]
            li.setData(EntryDelegate.PREVIEW, preview)
            li.setData(EntryDelegate.DETAILS, '  '.join(details))
            li.setData(EntryDelegate.COLOR, entry.get('color', ''))
            li.setData(EntryDelegate.PINNED, bool(entry.get('pinned', False)))
            li.setData(EntryDelegate.USE_COUNT, int(entry.get('use_count', 0) or 0))
            li.setData(EntryDelegate.HIGHLIGHT_TERMS, terms)
            if row_idx < 9:
                li.setData(EntryDelegate.INDEX_PREFIX, f'{row_idx + 1}. ')
            li.setToolTip(entry.get('html_content', ''))
            self.entry_list.addItem(li)
        self.entry_list.setCurrentRow(0)
        self.entry_list.blockSignals(False)
        empty = self.entry_list.count() == 0
        self.empty_label.setText(
            '暂无置顶或常用话术' if favorites_only and not filter_text else
            '没有找到匹配的话术' if filter_text else '暂无话术'
        )
        self.empty_label.setVisible(empty)
        self.entry_list.setVisible(not empty)

    def _send_current(self):
        if not self._composing:
            self._send_entry(self.entry_list.currentItem())

    def eventFilter(self, obj, event):
        if obj is self.search_edit and event.type() == QEvent.Type.InputMethod:
            self._composing = bool(event.preeditString())
        if event.type() == QEvent.Type.KeyPress and not self._composing:
            key = event.key()
            mods = event.modifiers()
            if Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
                digit_idx = key - Qt.Key.Key_1
                if (mods & Qt.KeyboardModifier.AltModifier) or obj is self.entry_list:
                    if digit_idx < self.entry_list.count():
                        self._send_entry(self.entry_list.item(digit_idx))
                    return True
            if obj is self.search_edit and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                step = 1 if key == Qt.Key.Key_Down else -1
                row = max(0, min(self.entry_list.currentRow() + step, self.entry_list.count() - 1))
                self.entry_list.setCurrentRow(row)
                return True
            if obj is self.entry_list and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._send_current()
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and not self._composing:
            self.close()
        else:
            super().keyPressEvent(event)


    def _on_search(self, text):
        self._refresh_entries(text.strip().lower())

    def _send_entry(self, item):
        if not item:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        group = item.data(self.ENTRY_GROUP_ROLE) or self._current_group()
        if not group:
            return
        entries = self.parent_app.data.get(group, [])
        if idx < 0 or idx >= len(entries):
            return
        html = entries[idx].get('html_content', '')
        if hasattr(self.parent_app, 'record_entry_usage'):
            self.parent_app.record_entry_usage(group, idx)
        target_hwnd = self.target_hwnd
        target_focus_hwnd = self.target_focus_hwnd
        self.close()
        # 等 Qt 完成弹窗隐藏和焦点释放后再开始恢复目标窗口。
        QTimer.singleShot(
            0,
            lambda: self.parent_app._do_paste_text(
                html,
                target_hwnd=target_hwnd,
                target_focus_hwnd=target_focus_hwnd,
            ),
        )

    def show_at_cursor(self):
        try:
            import win32gui
            self.target_hwnd = win32gui.GetForegroundWindow()
            self.target_focus_hwnd = get_focused_window(
                self.target_hwnd, win32gui, ctypes.windll.user32
            )
        except Exception:
            self.target_hwnd = None
            self.target_focus_hwnd = None
        cursor = QCursor.pos()
        # 跟随鼠标所在的显示器，而不是固定主屏；
        # 否则在外接副屏上触发时，弹窗会被强行夹回主屏。
        screen = QApplication.screenAt(cursor) or QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            x = max(geo.left(), min(cursor.x(), geo.right() - self.width()))
            y = max(geo.top(), min(cursor.y(), geo.bottom() - self.height()))
            self.move(x, y)
        else:
            self.move(cursor)
        self._composing = False
        self.search_edit.clear()
        self._load_data()
        self.search_edit.setFocus()
        self.show()


class HotkeyGroupPopup(QWidget):
    """多条话术共用同一快捷键时弹出的精简候选框。"""

    def __init__(self, parent_app=None):
        super().__init__(
            None,
            Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool,
        )
        self.parent_app = parent_app
        self.target_hwnd = None
        self.target_focus_hwnd = None
        self.setMinimumWidth(300)
        self.setMaximumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)
        self.header_label = QLabel('快捷键候选（按 1~9 或回车发送）')
        self.header_label.setObjectName('helperText')
        layout.addWidget(self.header_label)
        self.cand_list = QListWidget(self)
        self.cand_list.setItemDelegate(EntryDelegate(self.cand_list))
        self.cand_list.itemClicked.connect(self._send_item)
        self.cand_list.installEventFilter(self)
        layout.addWidget(self.cand_list)

    def show_candidates(self, hotkey_str, candidates, *, target_hwnd=None, target_focus_hwnd=None):
        self.target_hwnd = target_hwnd
        self.target_focus_hwnd = target_focus_hwnd
        self.header_label.setText(f'热键 {hotkey_str} 候选（按 1~9 或回车发送）')
        self.cand_list.clear()
        for row_idx, (group, idx, entry) in enumerate(candidates):
            plain = extract_preview(entry.get('html_content', ''))
            title = (entry.get('title', '') or '').strip()
            preview = truncate_preview(title if title else plain, MENU_PREVIEW_LENGTH)
            tags = entry.get('tags', [])
            item = QListWidgetItem(make_entry_label(preview, group, tags, show_group=True))
            item.setData(Qt.ItemDataRole.UserRole, (group, idx, entry.get('html_content', '')))
            item.setData(EntryDelegate.PREVIEW, preview)
            details = [group] + [f'#{t}' for t in tags]
            item.setData(EntryDelegate.DETAILS, '  '.join(details))
            item.setData(EntryDelegate.COLOR, entry.get('color', ''))
            item.setData(EntryDelegate.PINNED, bool(entry.get('pinned', False)))
            if row_idx < 9:
                item.setData(EntryDelegate.INDEX_PREFIX, f'{row_idx + 1}. ')
            self.cand_list.addItem(item)
        if self.cand_list.count() > 0:
            self.cand_list.setCurrentRow(0)
        self.adjustSize()
        cursor = QCursor.pos()
        screen = QApplication.screenAt(cursor) or QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            x = max(geo.left(), min(cursor.x(), geo.right() - self.width()))
            y = max(geo.top(), min(cursor.y(), geo.bottom() - self.height()))
            self.move(x, y)
        self.show()
        self.raise_()
        self.activateWindow()
        self.cand_list.setFocus()

    def eventFilter(self, obj, event):
        if obj is self.cand_list and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
                idx = key - Qt.Key.Key_1
                if idx < self.cand_list.count():
                    self._send_item(self.cand_list.item(idx))
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._send_item(self.cand_list.currentItem())
                return True
            if key == Qt.Key.Key_Escape:
                self.close()
                return True
        return super().eventFilter(obj, event)

    def _send_item(self, item):
        if not item or not self.parent_app:
            return
        group, idx, html = item.data(Qt.ItemDataRole.UserRole)
        target_hwnd = self.target_hwnd
        target_focus_hwnd = self.target_focus_hwnd
        self.close()
        if hasattr(self.parent_app, 'record_entry_usage'):
            self.parent_app.record_entry_usage(group, idx)
        QTimer.singleShot(
            0,
            lambda: self.parent_app._do_paste_text(
                html,
                target_hwnd=target_hwnd,
                target_focus_hwnd=target_focus_hwnd,
            ),
        )
