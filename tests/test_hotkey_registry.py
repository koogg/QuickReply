from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QMainWindow

from main_window import KefuHelperApp
from services.hotkey_registry import collect_entry_hotkeys, find_hotkey_conflicts
from widgets.quick_select import HotkeyGroupPopup


class HotkeyTestWindow(KefuHelperApp):
    def __init__(self):
        QMainWindow.__init__(self)
        self.group_order = ['售前', '售后']
        self.data = {
            '售前': [
                {'title': '问候', 'html_content': '<p>您好</p>', 'tags': [], 'hotkey': '<ctrl>+<alt>+1'},
            ],
            '售后': [
                {'title': '退货', 'html_content': '<p>请寄回</p>', 'tags': [], 'hotkey': '<ctrl>+<alt>+1'},
                {'title': '退款', 'html_content': '<p>已退款</p>', 'tags': [], 'hotkey': '<ctrl>+<alt>+2'},
            ],
        }
        self.settings = {'trigger_type': 'keyboard', 'trigger_key': '<ctrl>+<alt>+q', 'dock_hotkey': '<ctrl>+<alt>+d'}
        self.paste_calls = []

    def _do_paste_text(self, html, **kwargs):
        self.paste_calls.append((html, kwargs))


def test_collect_and_conflict_detection():
    data = {
        '售前': [{'title': '问候', 'html_content': '<p>您好</p>', 'tags': [], 'hotkey': '<ctrl>+<alt>+1'}],
        '售后': [{'title': '退货', 'html_content': '<p>退货</p>', 'tags': [], 'hotkey': '<ctrl>+<alt>+1'}],
    }
    settings = {'trigger_type': 'keyboard', 'trigger_key': '<ctrl>+<alt>+q', 'dock_hotkey': '<ctrl>+<alt>+d'}

    collected = collect_entry_hotkeys(data, ['售前', '售后'])
    assert len(collected['<ctrl>+<alt>+1']) == 2

    kind, _ = find_hotkey_conflicts('<ctrl>+<alt>+q', settings, data, ['售前', '售后'])
    assert kind == 'system'
    kind, _ = find_hotkey_conflicts('<ctrl>+<alt>+d', settings, data, ['售前', '售后'])
    assert kind == 'system'
    kind, shared = find_hotkey_conflicts(
        '<ctrl>+<alt>+1', settings, data, ['售前', '售后'],
        exclude_group='售前', exclude_index=0,
    )
    assert kind == 'shared'
    assert len(shared) == 1
    kind, _ = find_hotkey_conflicts(
        '<ctrl>+<alt>+1', settings, {'售前': data['售前']}, ['售前'],
        exclude_group='售前', exclude_index=0,
    )
    assert kind is None


def test_entry_hotkey_single_sends_directly_and_shared_opens_group_popup(qapp, monkeypatch):
    window = HotkeyTestWindow()
    monkeypatch.setattr(window, 'record_entry_usage', lambda g, i: None)

    # 单条匹配直接发送
    window.on_entry_hotkey_triggered('<ctrl>+<alt>+2')
    assert [c[0] for c in window.paste_calls] == ['<p>已退款</p>']

    # 多条共用弹出分组候选
    window.on_entry_hotkey_triggered('<ctrl>+<alt>+1')
    popup = window.hotkey_group_popup
    assert isinstance(popup, HotkeyGroupPopup)
    assert popup.isVisible()
    assert popup.cand_list.count() == 2

    QTest.keyClick(popup.cand_list, Qt.Key.Key_2)
    qapp.processEvents()
    assert [c[0] for c in window.paste_calls] == ['<p>已退款</p>', '<p>请寄回</p>']
    popup.deleteLater()
    window.deleteLater()
