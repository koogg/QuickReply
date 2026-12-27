"""主窗口结果浏览、定位与选择恢复，以及快选窗共用的分组和查询逻辑。"""
from PyQt6.QtCore import QItemSelection, QItemSelectionModel, QSignalBlocker, Qt
from PyQt6.QtWidgets import QListWidgetItem

from config import LIST_PREVIEW_LENGTH
from services.group_tree import format_group_display
from services.search_service import iter_matching_entries, split_search_terms


def populate_groups(view, data, order, role, selected, *, skip_empty=False):
    with QSignalBlocker(view):
        view.clear()
        row = 0
        for group in order:
            entries = data.get(group)
            if entries is None or (skip_empty and not entries):
                continue
            if group == selected:
                row = view.count()
            item = QListWidgetItem(format_group_display(group, len(entries)))
            item.setData(role, group)
            item.setToolTip(group)
            view.addItem(item)
        view.setCurrentRow(row)


def query_entries(view, data, groups, text, favorites_only, show):
    """返回是否仍在搜索。等待后台结果期间清空旧行，防止误选。"""
    if view.search_task.search(data, groups, text, show, favorites_only=favorites_only):
        view.model().reset_matches([], {})
        return True
    show(iter_matching_entries(data, groups, text, favorites_only=favorites_only, defer_preview=True))
    return False


class EntryResultsMixin:
    def refresh_group_list(self, selected_group=None):
        selected_group = selected_group or self.get_current_group()
        populate_groups(self.group_list, self.data, self.group_order, self.GROUP_ROLE, selected_group)
        if getattr(self, 'floating_search', None):
            self.floating_search.refresh_groups()
        if getattr(self, 'quick_popup', None):
            if self.quick_popup.isVisible():
                self.quick_popup.refresh_data(keep_group=True)
            else:
                self.quick_popup.entry_list.clear()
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
        current_group = self.get_current_group()
        groups = self.group_order if (filter_text or favorites_only) else [current_group]
        self._pending_selection = None
        if query_entries(self.entry_list, self.data, groups, filter_text, favorites_only,
                         lambda rows: self._show_entries(rows, filter_text, favorites_only, current_group)):
            self.scope_label.setText('正在搜索…')
            self.scope_label.setToolTip('')
            self.scope_label.show()
            self.empty_label.hide()
            self._update_actions()

    def _show_entries(self, matches, filter_text, favorites_only, current_group):
        show_group = bool(filter_text or favorites_only)
        terms = split_search_terms(filter_text)
        self.entry_list.set_matches(matches, terms, LIST_PREVIEW_LENGTH, group_role=self.ENTRY_GROUP_ROLE,
                                    show_group=show_group, show_usage=True)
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
        if self._pending_selection:
            self._restore_selection(self._pending_selection)
            self._pending_selection = None
        self._update_actions()

    def _on_search_text_changed(self, text):
        self.refresh_entry_list(text.strip().lower())

    def _select_entry(self, group, index):
        if self.entry_list.search_task.pending:
            self._pending_selection = {group: {index}}
            return True
        for row, match in enumerate(self.entry_list.model().matches):
            if match[:2] == (group, index):
                item = self.entry_list.item(row)
                self.entry_list.setCurrentRow(row)
                self.entry_list.scrollTo(item)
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
        if self.entry_list.search_task.pending:
            self._pending_selection = positions
            return
        self._restore_selection(positions)

    def _restore_selection(self, positions):
        # 连续多选合并成区间，一次通知视图，避免逐行更新按钮和选择状态。
        selection = QItemSelection()
        start = last = None
        for row, (group, index, _, _) in enumerate(self.entry_list.model().matches):
            if index not in positions.get(group, ()):
                continue
            if last is None or row != last.row() + 1:
                if start is not None:
                    selection.select(start, last)
                start = self.entry_list.item(row)
            last = self.entry_list.item(row)
        if start is not None:
            selection.select(start, last)
            model = self.entry_list.selectionModel()
            model.select(selection, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            first = self.entry_list.item(selection[0].top())
            model.setCurrentIndex(first, QItemSelectionModel.SelectionFlag.NoUpdate)
            self.entry_list.scrollTo(first)

    def _show_entry_context_menu(self, pos):
        item = self.entry_list.indexAt(pos)
        if item.isValid():
            if self.entry_list.selectionModel().isSelected(item):
                self.entry_list.selectionModel().setCurrentIndex(item, QItemSelectionModel.SelectionFlag.NoUpdate)
            else:
                self.entry_list.setCurrentIndex(item)
        self._entry_actions_menu(self.entry_list.mapToGlobal(pos))
