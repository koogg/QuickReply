"""主窗口分组对话框、菜单及分支操作。"""
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QVBoxLayout, QInputDialog, QMessageBox, QMenu, QLineEdit, QDialog, QComboBox, QDialogButtonBox,
    QFormLayout,
)
from services.group_tree import (
    GROUP_SEP, delete_group_tree, insert_subgroup_order, move_group_block, rename_group_tree,
    reparent_group_tree, split_group_path,
)
from widgets.app_ui import toolbar_icon


class AddGroupDialog(QDialog):
    """选择任意现有分组作为直接父级。"""

    def __init__(self, groups, parent=None, *, default_parent='', moving_name=None):
        super().__init__(parent)
        self.setWindowTitle('移动分组' if moving_name is not None else '新建分组')
        self.setWindowIcon(toolbar_icon('group'))
        self.setMinimumWidth(320)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setSpacing(8)

        self.parent_combo = QComboBox(self)
        self.parent_combo.addItem('无（顶层分组）', '')
        self.parent_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.parent_combo.setMinimumContentsLength(16)
        for g in groups:
            self.parent_combo.addItem(g, g)
            self.parent_combo.setItemData(self.parent_combo.count() - 1, g, Qt.ItemDataRole.ToolTipRole)
        if default_parent:
            idx = self.parent_combo.findData(default_parent)
            self.parent_combo.setCurrentIndex(max(0, idx))
        form.addRow('所属分组:', self.parent_combo)

        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText('请输入分组名称')
        if moving_name is not None:
            self.name_edit.setText(moving_name)
            self.name_edit.setReadOnly(True)
        form.addRow('分组名称:', self.name_edit)
        layout.addLayout(form)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)
        (self.name_edit if moving_name is None else self.parent_combo).setFocus()

    def setTextValue(self, text):
        self.name_edit.setText(text)

    def textValue(self):
        return self.name_edit.text()

    def parentGroup(self):
        return self.parent_combo.currentData() or ''


class GroupActionsMixin:
    def _group_name_dialog(self, old_name):
        dialog = QInputDialog(self)
        dialog.setWindowTitle('重命名分组')
        dialog.setWindowIcon(toolbar_icon('rename'))
        dialog.setLabelText('新名称:')
        dialog.setTextValue(old_name)
        accepted = dialog.exec() == QInputDialog.DialogCode.Accepted
        name = dialog.textValue()
        dialog.deleteLater()
        return name, accepted

    def _show_group_context_menu(self, pos):
        item = self.group_list.itemAt(pos)
        menu = QMenu(self)
        add_top_action = menu.addAction('新建一级分组')
        add_top_action.triggered.connect(lambda: self.add_group(default_parent=''))
        if item:
            self.group_list.setCurrentItem(item)
            group = item.data(self.GROUP_ROLE)
            add_sub_action = menu.addAction('新建子分组')
            add_sub_action.triggered.connect(lambda: self.add_group(default_parent=group))
            menu.addSeparator()
            rename_action = menu.addAction('重命名分组')
            rename_action.triggered.connect(self.rename_group)
            menu.addAction('移动到其他分组…', self.reparent_group)
            delete_action = menu.addAction('删除分组')
            delete_action.triggered.connect(self.delete_group)
        menu.exec(self.group_list.mapToGlobal(pos))

    def add_group(self, checked=False, *, default_parent=''):
        dialog = AddGroupDialog(
            [group for group in self.group_order if group in self.data],
            parent=self, default_parent=default_parent,
        )
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        name = dialog.textValue().strip()
        parent_name = dialog.parentGroup()
        dialog.deleteLater()
        if not accepted or not name:
            return
        if GROUP_SEP in name:
            QMessageBox.warning(self, '提示', f'分组名称不能包含“{GROUP_SEP}”')
            return
        full_name = f'{parent_name}{GROUP_SEP}{name}' if parent_name else name
        if full_name in self.data:
            QMessageBox.warning(self, '提示', '该层级已有同名分组')
            return
        order = insert_subgroup_order(self.group_order, parent_name, full_name)
        if self._commit_groups({**self.data, full_name: []}, order):
            self.refresh_group_list(full_name)

    def reparent_group(self):
        group = self.get_current_group()
        if not group:
            return
        parent, leaf = split_group_path(group)
        candidates = [
            path for path in self.group_order if path in self.data
            and path != group and not path.startswith(f'{group}{GROUP_SEP}')
        ]
        dialog = AddGroupDialog(candidates, self, default_parent=parent or '', moving_name=leaf)
        if parent and parent not in candidates:
            dialog.parent_combo.addItem(parent, parent)
            dialog.parent_combo.setCurrentIndex(dialog.parent_combo.count() - 1)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        destination = dialog.parentGroup()
        dialog.deleteLater()
        if not accepted or destination == (parent or ''):
            return
        try:
            data, order, new_name = reparent_group_tree(self.data, self.group_order, group, destination)
        except ValueError as error:
            QMessageBox.warning(self, '无法移动分组', str(error))
            return
        if self._commit_groups(data, order):
            self.refresh_group_list(new_name)

    def rename_group(self):
        old_name = self.get_current_group()
        if not old_name:
            return
        _, old_leaf = split_group_path(old_name)
        name, ok = self._group_name_dialog(old_leaf)
        if ok and name.strip():
            try:
                data, order, new_name = rename_group_tree(
                    self.data, self.group_order, old_name, name.strip()
                )
            except ValueError as e:
                QMessageBox.warning(self, '提示', str(e))
                return
            if self._commit_groups(data, order):
                self.refresh_group_list(new_name)

    def delete_group(self):
        group = self.get_current_group()
        if not group:
            return
        data, order, removed = delete_group_tree(self.data, self.group_order, group)
        sub_count = len(removed) - 1
        entry_count = sum(len(self.data[path]) for path in removed)
        extra = f'及其下 {sub_count} 个子分组' if sub_count else ''
        confirm = QMessageBox.question(
            self, '确认删除',
            f'将删除分组「{group}」{extra}，共 {entry_count} 条话术。\n'
            '删除前会创建快照，可在「设置 → 数据与备份」中打开数据管理并恢复。',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if confirm == QMessageBox.StandardButton.Yes:
            if not self._create_pre_action_snapshot():
                QMessageBox.warning(self, '无法删除分组', '操作前快照创建失败，分组已保留。')
                return
            if self._commit_groups(data, order):
                self.refresh_group_list()

    def _move_group(self, offset):
        group = self.get_current_group()
        if group is None:
            return
        order = move_group_block(self.group_order, group, offset)
        if order != self.group_order and self._commit_groups(self.data, order):
            self.refresh_group_list(group)
