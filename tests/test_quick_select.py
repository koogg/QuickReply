from widgets.quick_select import QuickSelectPopup


class FakeParent:
    group_order = ['默认组']
    data = {
        '默认组': [
            {'html_content': '<p>单击发送</p>', 'tags': []},
        ],
    }

    def __init__(self):
        self.paste_calls = []

    def _do_paste_text(self, html, **kwargs):
        self.paste_calls.append((html, kwargs))


def test_single_click_defers_one_paste_with_original_focus(qapp):
    parent = FakeParent()
    popup = QuickSelectPopup(parent)
    popup.target_hwnd = 20
    popup.target_focus_hwnd = 21

    popup._send_entry(popup.entry_list.item(0))

    assert parent.paste_calls == []
    qapp.processEvents()
    assert parent.paste_calls == [
        (
            '<p>单击发送</p>',
            {'target_hwnd': 20, 'target_focus_hwnd': 21, 'usage_entry': parent.data['默认组'][0]},
        )
    ]


def test_quick_select_splitter_keeps_both_panels_and_uses_main_background(qapp):
    popup = QuickSelectPopup(FakeParent())
    popup.show()
    qapp.processEvents()

    assert popup.main_splitter.childrenCollapsible() is False
    assert popup.left_panel.minimumWidth() == 100
    assert popup.right_panel.minimumWidth() == 220

    popup.main_splitter.setSizes([0, 10_000])
    qapp.processEvents()
    assert popup.main_splitter.sizes()[0] >= 100

    popup.main_splitter.setSizes([10_000, 0])
    qapp.processEvents()
    assert popup.main_splitter.sizes()[1] >= 220
    from widgets.theme import CANVAS
    assert popup.palette().window().color().name() == CANVAS

    popup.close()
    popup.deleteLater()
    qapp.processEvents()


def test_quick_select_searches_all_groups_and_sends_result_group(qapp):
    class MultiGroupParent(FakeParent):
        group_order = ['售前', '售后']
        data = {
            '售前': [
                {'html_content': '<p>产品价格</p>', 'tags': ['报价']},
            ],
            '售后': [
                {'html_content': '<p>退款进度</p>', 'tags': ['退款']},
            ],
        }

    parent = MultiGroupParent()
    popup = QuickSelectPopup(parent)
    popup.target_hwnd = 20
    popup.target_focus_hwnd = 21

    popup.search_edit.setText('退款')
    qapp.processEvents()

    assert popup.entry_list.count() == 1
    result = popup.entry_list.item(0)
    assert result.data(popup.ENTRY_GROUP_ROLE) == '售后'
    assert popup.scope_label.text() == '全部分组 · 搜索结果'
    assert '[售后]' in result.text()

    popup._send_entry(result)
    qapp.processEvents()
    assert parent.paste_calls[0][0] == '<p>退款进度</p>'


def test_scope_and_shortcut_bar_adapt_to_available_width(qapp):
    from PyQt6.QtTest import QTest

    parent = FakeParent()
    path = '客户服务与售后跟踪/' * 4 + '进度'
    parent.group_order = [path]
    entries = [{'title': f'常用回复第{i}条', 'html_content': '内容', 'shortcut_order': i}
               for i in range(12)]
    parent.data = {path: entries[:1]}
    popup = QuickSelectPopup(parent)
    popup.resize(420, 320)
    popup.show()
    qapp.processEvents()
    assert popup.scope_label.text() == '进度'
    assert popup.scope_label.toolTip() == path
    bar = popup.shortcut_bar
    assert not bar.horizontalScrollBar().isVisible()
    compact = bar.height()
    parent.data[path] = entries
    popup.refresh_shortcuts()
    QTest.qWait(20)
    assert bar.horizontalScrollBar().isVisible()
    assert bar.height() > compact
    parent.data[path] = entries[:1]
    popup.refresh_shortcuts()
    QTest.qWait(20)
    assert bar.height() == compact
    popup.close()


def test_bottom_menu_empty_result_keeps_query_and_accepts_typing(qapp, monkeypatch):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    from widgets.search_widget import FloatingSearchWidget

    parent = FakeParent()
    parent.settings = {'dock_position': '底部'}
    monkeypatch.setattr(FloatingSearchWidget, 'update_position', lambda self: None)
    dock = FloatingSearchWidget(parent)
    dock.show()
    dock.search_edit.setText('x')
    dock._do_search()
    message, = dock.results_menu.actions()
    assert message.text() == '没有匹配的话术' and not message.isEnabled()
    QTest.keyClick(dock.search_edit, Qt.Key.Key_Return)
    QTest.keyClicks(dock.results_menu, 'y')
    assert dock.search_edit.text() == 'xy' and not parent.paste_calls
    dock.search_edit.setText('单击')
    dock._do_search()
    assert dock.results_menu.actions()[0].isEnabled()
    dock.search_edit.clear()
    assert not dock.results_menu.isVisible()
    dock.stop_dock()
    dock.deleteLater()


def test_keyboard_navigation_composition_and_escape(qapp):
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QInputMethodEvent
    from PyQt6.QtTest import QTest

    parent = FakeParent()
    parent.data = {'默认组': [{'html_content': text, 'tags': []} for text in ['第一条', '第二条']]}
    popup = QuickSelectPopup(parent)
    popup.show()
    QTest.keyClick(popup.search_edit, Qt.Key.Key_Down)
    assert popup.entry_list.currentRow() == 1
    qapp.sendEvent(popup.search_edit, QInputMethodEvent('ce', []))
    QTest.keyClick(popup.search_edit, Qt.Key.Key_Return)
    qapp.processEvents()
    assert not parent.paste_calls
    qapp.sendEvent(popup.search_edit, QInputMethodEvent('', []))
    QTest.keyClick(popup.search_edit, Qt.Key.Key_Return)
    qapp.processEvents()
    assert [call[0] for call in parent.paste_calls] == ['第二条']
    popup.show()
    popup.search_edit.setText('找不到')
    QTest.keyClick(popup.search_edit, Qt.Key.Key_Return)
    QTest.keyClick(popup.search_edit, Qt.Key.Key_Escape)
    qapp.processEvents()
    assert not popup.isVisible()
    assert len(parent.paste_calls) == 1


def test_quick_select_numeric_shortcut_sends_entry(qapp):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    parent = FakeParent()
    parent.data = {'默认组': [{'html_content': f'<p>第{i}条</p>', 'tags': []} for i in range(1, 5)]}
    popup = QuickSelectPopup(parent)
    popup.target_hwnd = 30
    popup.target_focus_hwnd = 31
    popup.show()

    QTest.keyClick(popup.search_edit, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier)
    qapp.processEvents()
    assert [call[0] for call in parent.paste_calls] == ['<p>第2条</p>']

    popup.show()
    QTest.keyClick(popup.entry_list, Qt.Key.Key_4)
    qapp.processEvents()
    assert [call[0] for call in parent.paste_calls] == ['<p>第2条</p>', '<p>第4条</p>']
def test_shortcut_buttons_share_paste_flow_in_quick_select_and_right_dock(qapp):
    from widgets.search_widget import FloatingSearchWidget

    parent = FakeParent()
    parent.settings = {'dock_position': '右侧'}
    parent.data = {
        '默认组': [
            {'html_content': '<p>未添加</p>'},
            {'html_content': '<p>第二条</p>', 'shortcut_order': 9},
            {'html_content': '<p>第一条</p>', 'shortcut_order': 1},
        ],
    }
    popup = QuickSelectPopup(parent)
    popup.target_hwnd, popup.target_focus_hwnd = 20, 21
    popup.show()
    assert popup.shortcut_bar.isVisible()
    popup.shortcut_bar.row.itemAt(0).widget().click()
    qapp.processEvents()
    assert not popup.isVisible()
    assert parent.paste_calls == [
        ('<p>第一条</p>', {'target_hwnd': 20, 'target_focus_hwnd': 21, 'usage_entry': parent.data['默认组'][2]}),
    ]

    dock = FloatingSearchWidget(parent)
    dock.show()
    dock.last_tracked_hwnd, dock.last_tracked_focus_hwnd = 30, 31
    assert dock.shortcut_bar.isVisible()
    dock.shortcut_bar.row.itemAt(1).widget().click()
    assert parent.paste_calls[-1] == (
        '<p>第二条</p>', {'target_hwnd': 30, 'target_focus_hwnd': 31, 'usage_entry': parent.data['默认组'][1]},
    )
    dock.set_orientation('底部')
    assert not dock.shortcut_bar.isVisible()
    dock.stop_dock()
    popup.deleteLater()
    dock.deleteLater()


def test_popup_loads_once_per_open_and_reuses_shortcut_button(qapp, monkeypatch):
    parent = FakeParent()
    parent.data = {'默认组': [{'title': '一', 'shortcut_order': 0}, {'title': '二'}]}
    popup = QuickSelectPopup(parent, defer_load=True)
    resets = []
    popup.entry_list.model().modelReset.connect(lambda: resets.append(1))
    popup.show_at_cursor()
    assert len(resets) == 1
    first = popup.shortcut_bar.row.itemAt(0).widget()
    popup.search_edit.setText('一')
    popup.hide()
    parent.data['默认组'] = [{'title': '一'}, {'title': '二', 'shortcut_order': 0}]
    resets.clear()
    popup.show_at_cursor()
    assert len(resets) == 1 and popup.entry_list.count() == 2
    assert popup.shortcut_bar.row.itemAt(0).widget() is first
    sent = []
    monkeypatch.setattr(popup.shortcut_bar, '_send_entry', lambda *args: sent.append(args))
    first.click()
    assert sent == [('默认组', 1)] and first.text() == '二'
    popup.hide()
    popup.deleteLater()


def test_narrow_popup_keeps_numbered_entries_inside_viewport(qapp):
    parent = FakeParent()
    parent.data = {'默认组': [{'html_content': '较长的话术内容' * 80} for _ in range(50)]}
    popup = QuickSelectPopup(parent)
    popup.resize(popup.minimumSize())
    popup.show()
    qapp.processEvents()
    view = popup.entry_list
    assert view.verticalScrollBar().maximum() > 0
    assert view.horizontalScrollBar().maximum() == 0
    assert view.visualRect(view.currentIndex()).width() == view.viewport().width()
    popup.hide()
    popup.deleteLater()
