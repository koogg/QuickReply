from html import escape

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QHBoxLayout, QLayout, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from config import ENTRY_COLORS
from services.entry_management import ordered_shortcuts
from services.search_service import get_entry_preview, truncate_preview


def add_color_choices(combo):
    for value, label in ENTRY_COLORS:
        if value:
            pixmap = QPixmap(12, 12)
            pixmap.fill(QColor(value))
            combo.addItem(QIcon(pixmap), label, value)
        else:
            combo.addItem(label, '')


class BatchEntryDialog(QDialog):
    def __init__(self, count, parent):
        super().__init__(parent)
        self.setWindowTitle(f'批量编辑 · {count} 条话术')
        layout = QFormLayout(self)
        self.color_combo = QComboBox()
        self.color_combo.addItem('保持原颜色')
        add_color_choices(self.color_combo)
        layout.addRow('标记色', self.color_combo)
        self.tags_edit = QLineEdit()
        self.tags_edit.setPlaceholderText('逗号分隔，追加到已有标签')
        layout.addRow('追加标签', self.tags_edit)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def changes(self):
        tags = self.tags_edit.text().replace('，', ',').split(',')
        return self.color_combo.currentData(), [tag.strip() for tag in tags if tag.strip()]


class ShortcutOrderDialog(QDialog):
    def __init__(self, shortcuts, parent):
        super().__init__(parent)
        self.setWindowTitle('管理快捷短语')
        self.resize(430, 320)
        layout = QVBoxLayout(self)
        self.items = QListWidget()
        self.items.setAccessibleName('快捷短语顺序，可拖动排序')
        self.items.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        for group, index, entry in shortcuts:
            item = QListWidgetItem(f'{get_entry_preview(entry, 28) or "未命名话术"}  ·  {group}')
            item.setData(Qt.ItemDataRole.UserRole, (group, index))
            self.items.addItem(item)
        layout.addWidget(self.items)
        actions = QHBoxLayout()
        for label, offset in (('上移', -1), ('下移', 1)):
            button = QPushButton(label)
            button.clicked.connect(lambda _, step=offset: self._move(step))
            actions.addWidget(button)
        remove = QPushButton('移出短语栏')
        remove.clicked.connect(self._remove)
        actions.addWidget(remove)
        actions.addStretch()
        layout.addLayout(actions)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.items.setCurrentRow(0)

    def _move(self, offset):
        row = self.items.currentRow()
        target = row + offset
        if row >= 0 and 0 <= target < self.items.count():
            self.items.insertItem(target, self.items.takeItem(row))
            self.items.setCurrentRow(target)

    def _remove(self):
        if self.items.currentRow() >= 0:
            self.items.takeItem(self.items.currentRow())

    def positions(self):
        return [self.items.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.items.count())]


class ShortcutBar(QScrollArea):
    def __init__(self, send_entry, parent=None):
        super().__init__(parent)
        self._send_entry = send_entry
        self.setAccessibleName('快捷短语')
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.row = QHBoxLayout(content)
        self.row.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.row.setContentsMargins(4, 2, 4, 2)
        self.row.setSpacing(4)
        self.row.addStretch()
        self.setWidget(content)
        self.horizontalScrollBar().rangeChanged.connect(self._fit_height)
        self.hide()

    def refresh(self, data, groups):
        shortcuts = ordered_shortcuts(data, groups)
        while self.row.count() - 1 > len(shortcuts):
            button = self.row.takeAt(self.row.count() - 2).widget()
            button.hide()
            button.deleteLater()
        for slot, (group, index, entry) in enumerate(shortcuts):
            title = get_entry_preview(entry, 60) or '未命名话术'
            if slot == self.row.count() - 1:
                button = QPushButton()
                button.setObjectName('shortcutButton')
                button.clicked.connect(lambda _, btn=button: self._send_entry(*btn.position))
                self.row.insertWidget(slot, button)
                button.show()
            else:
                button = self.row.itemAt(slot).widget()
            button.position = (group, index)
            if button.accessibleName() != title:
                button.setText(truncate_preview(title, 9).replace('&', '&&'))
                button.setAccessibleName(title)
            button.setToolTip(f'{escape(group)}<br>{escape(title)}')
        self._fit_height()
        self.setVisible(bool(shortcuts))

    def _fit_height(self):
        bar = self.horizontalScrollBar()
        if self.row.count() > 1:
            margins = self.row.contentsMargins()
            height = self.row.itemAt(0).widget().sizeHint().height() + margins.top() + margins.bottom()
            if bar.maximum() > 0:
                height += bar.sizeHint().height()
            self.setFixedHeight(height)
