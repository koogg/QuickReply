"""吸附面板和底部菜单共用的查询、展示、结果选择及发送。"""
from itertools import islice
from PyQt6.QtCore import Qt, QTimer, QPoint, QRect
from PyQt6.QtWidgets import QMenu
from config import MENU_PREVIEW_LENGTH
from services.search_service import (
    get_entry_preview, iter_matching_entries, make_entry_label, split_search_terms,
)


class DockResultsMixin:
    def on_search_text_changed(self, text):
        self.result_list.search_task.stop()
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
        if self._orientation == '右侧':
            self._hide_result_send_button()
            self.result_list.setEnabled(False)
        elif self.results_menu:
            self._close_results_menu()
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
        self.result_list.setEnabled(True)
        group_filter = self.group_combo.currentData() if hasattr(self, 'group_combo') else ''
        limit = 200 if (group_filter and not self.pending_search_text) else 50
        if self.parent_app and self.result_list.search_task.search(
                self.parent_app.data, self.parent_app.group_order, self.pending_search_text,
                lambda rows: self._show_list_results(rows, group_filter),
                favorites_only=group_filter == '__favorites__', limit=limit):
            self._hide_result_send_button()
            self.result_list.model().reset_matches([], {})
            self.empty_label.setText('正在搜索…')
            self.empty_label.show()
            self.result_list.hide()
            self.result_hint.hide()
            return
        self._show_list_results(self._collect_results(limit, group_filter=group_filter), group_filter)

    def _show_list_results(self, results, group_filter):
        terms = split_search_terms(self.pending_search_text)
        show_group = bool(self.pending_search_text or not group_filter or group_filter == '__favorites__')
        self._hide_result_send_button()
        self.result_list.set_matches(results, terms, MENU_PREVIEW_LENGTH,
                                     group_role=Qt.ItemDataRole.UserRole + 1, show_group=show_group,
                                     numbered=True, tag_badges=True)
        self.result_list.setCurrentRow(0)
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
        if not self.result_list.isEnabled():
            return
        item = self.result_list.indexAt(pos)
        if not item.isValid():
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

    def _close_results_menu(self):
        if self.results_menu:
            self.results_menu.close()
            self.results_menu.deleteLater()
            self.results_menu = None

    def _show_menu_results(self):
        if self.parent_app and self.result_list.search_task.search(
                self.parent_app.data, self.parent_app.group_order, self.pending_search_text,
                self._open_menu_results, limit=15):
            self._close_results_menu()
            return
        self._open_menu_results(self._collect_results(15))

    def _open_menu_results(self, results):
        self._close_results_menu()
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

    def _on_menu_selected(self):
        action = self.sender()
        if action:
            entry = None
            payload = action.data()
            if isinstance(payload, tuple) and len(payload) == 3:
                group, idx, html = payload
                entries = self.parent_app.data.get(group, [])
                if not 0 <= idx < len(entries) or entries[idx].get('html_content') != html:
                    return
                entry = entries[idx]
            else:
                html = payload
            if html and self.last_tracked_hwnd:
                self.parent_app._do_paste_text(
                    html, usage_entry=entry,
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
            if html:
                paste_options = {} if auto_enter is None else {'auto_enter': auto_enter}
                self.parent_app._do_paste_text(
                    html, usage_entry=entries[idx],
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
