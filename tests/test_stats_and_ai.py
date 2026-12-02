import io
import json
from datetime import date, timedelta

from services.ai_assistant import (
    AI_PROMPT_TEMPLATES,
    DEFAULT_SYSTEM_PROMPT,
    build_chat_messages,
    recall_relevant_entries,
    request_ai_reply,
)
from services.stats_service import clear_usage_stats, record_daily_send, summarize_usage
from widgets.data_manager import DataManagerMixin
from widgets.settings_dialog import SettingsDialog
from widgets.stats_ai_dialogs import AIReplyDialog, UsageStatsDialog


def test_daily_stats_summary_and_clear():
    today = date(2026, 12, 2)
    settings = {}
    record_daily_send(settings, today=today - timedelta(days=90))
    record_daily_send(settings, today=today - timedelta(days=5))
    record_daily_send(settings, today=today)
    record_daily_send(settings, today=today)

    # 超出保留窗口的旧记录应被裁剪
    assert (today - timedelta(days=90)).isoformat() not in settings['usage_daily']

    data = {
        '售前': [
            {'title': '欢迎', 'html_content': '<p>您好</p>', 'tags': [], 'use_count': 4, 'last_used_at': '2026-12-02T10:00:00'},
            {'title': '空闲', 'html_content': '<p>暂无</p>', 'tags': [], 'use_count': 0},
        ],
        '售后': [
            {'title': '退货', 'html_content': '<p>请寄回</p>', 'tags': [], 'use_count': 2, 'last_used_at': '2026-12-01T10:00:00'},
        ],
    }
    stats = summarize_usage(data, ['售前', '售后'], settings, today=today)
    assert stats['total_entries'] == 3
    assert stats['total_sends'] == 6
    assert stats['today_sends'] == 2
    assert stats['last_30_days_sends'] == 3
    assert stats['top_entries'][0]['preview'] == '欢迎'

    clear_usage_stats(data, settings)
    cleared = summarize_usage(data, ['售前', '售后'], settings, today=today)
    assert cleared['total_sends'] == 0
    assert cleared['today_sends'] == 0


def test_local_recall_and_mocked_ai_request():
    data = {
        '物流': [
            {'title': '发货时效', 'html_content': '<p>付款后48小时内发出顺丰快递</p>', 'tags': ['发货', '快递'], 'pinned': True},
            {'title': '退货流程', 'html_content': '<p>7天无理由退货</p>', 'tags': ['售后']},
        ]
    }
    recalled = recall_relevant_entries('什么时候发货 发什么快递', data, ['物流'], top_k=2)
    assert recalled[0]['preview'] == '发货时效'
    messages = build_chat_messages('什么时候发货', recalled)
    assert '付款后48小时内发出顺丰快递' in messages[1]['content']

    class FakeResp:
        def __init__(self, body):
            self._buf = io.BytesIO(body.encode('utf-8'))

        def read(self):
            return self._buf.read()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    seen = {}

    def fake_opener(req, timeout=0):
        seen['url'] = req.full_url
        seen['auth'] = req.get_header('Authorization')
        return FakeResp(json.dumps({'choices': [{'message': {'content': '亲，48小时内发顺丰哦~'}}]}))

    reply, err = request_ai_reply(
        'https://api.example.com/v1', 'sk-secret', 'demo-model', messages, opener=fake_opener,
    )
    assert err == ''
    assert reply == '亲，48小时内发顺丰哦~'
    assert seen == {
        'url': 'https://api.example.com/v1/chat/completions',
        'auth': 'Bearer sk-secret',
    }


def test_export_sanitizes_api_key_and_dialogs_render(qapp):
    sanitized = DataManagerMixin._sanitize_settings_for_export({
        'theme': 'dark',
        'ai_api_key': 'sk-must-not-export',
        'ai_api_key_dpapi': 'must-not-export-either',
    })
    assert sanitized == {'theme': 'dark'}

    data = {'售前': [{'title': '发货', 'html_content': '<p>48小时发</p>', 'tags': [], 'use_count': 2}]}
    stats_dlg = UsageStatsDialog(data, ['售前'], {'usage_daily': {date.today().isoformat(): 2}})
    assert stats_dlg.summary_labels['total_sends'].text() == '2'
    stats_dlg.deleteLater()

    ai_dlg = AIReplyDialog(data, ['售前'], {'ai_enabled': False}, lambda *a, **kw: None)
    ai_dlg.query_edit.setPlainText('什么时候发货')
    assert ai_dlg.recall_list.count() == 1
    assert ai_dlg.prompt_edit.toPlainText() == DEFAULT_SYSTEM_PROMPT
    assert ai_dlg.prompt_combo.count() == 1 + len(AI_PROMPT_TEMPLATES)
    ai_dlg.prompt_combo.setCurrentIndex(2)
    assert ai_dlg.prompt_edit.toPlainText() == AI_PROMPT_TEMPLATES[1][1]
    ai_dlg.deleteLater()

    settings_dlg = SettingsDialog({'ai_enabled': True})
    assert settings_dlg.ai_prompt_edit.toPlainText() == DEFAULT_SYSTEM_PROMPT
    settings_dlg.ai_template_combo.setCurrentIndex(2)
    assert settings_dlg.get_settings()['ai_system_prompt'] == AI_PROMPT_TEMPLATES[2][1]
    settings_dlg.deleteLater()


def test_ai_paste_without_dock_selects_target_and_preserves_draft(qapp, monkeypatch):
    from widgets import stats_ai_dialogs as dialogs
    from PyQt6.QtWidgets import QDialog

    calls = []
    dialog = AIReplyDialog({}, [], {'send_mode': 'paste_and_enter'},
                           lambda html, **options: calls.append((html, options)))
    dialog.reply_edit.setPlainText('您好 <客户>\n第二行[分段]')
    dialog.show()
    dialog.paste_btn.click()
    assert dialog.isVisible() and dialog.reply_edit.toPlainText().endswith('[分段]')
    assert dialog._target_timer.isActive() and not calls

    foreground = 21
    monkeypatch.setattr(dialogs.win32gui, 'GetForegroundWindow', lambda: foreground)
    monkeypatch.setattr(dialogs.win32gui, 'IsIconic', lambda hwnd: False)
    monkeypatch.setattr(dialogs, '_external_window_title',
                        lambda hwnd: '测试聊天' if hwnd == 21 else '')
    monkeypatch.setattr(dialogs, '_window_owner', lambda hwnd: (1, 2))
    monkeypatch.setattr(dialogs, 'get_focused_window', lambda *args: 22)
    dialog._capture_paste_target()
    foreground = 0
    monkeypatch.setattr(dialog, 'isActiveWindow', lambda: True)
    dialog._capture_paste_target()
    assert dialog.target_label.text() == '粘贴目标：测试聊天'
    dialog.paste_btn.click()
    assert dialog.result() == QDialog.DialogCode.Accepted and not calls
    qapp.processEvents()
    assert calls == [('<p>您好 &lt;客户&gt;</p><p>第二行[分段]</p>', {
        'target_hwnd': 21, 'target_focus_hwnd': 22,
        'auto_enter': False, 'split_segments': False,
    })]


def test_ai_paste_disables_segment_enters():
    from widgets.paste_controller import PasteControllerMixin

    operations = PasteControllerMixin()._build_paste_operations(
        '<p>第一段[分段]第二段</p>', split_segments=False,
    )
    assert [(operation[0], operation[-1]) for operation in operations] == [
        ('html', '第一段[分段]第二段'),
    ]


def test_ai_remembers_selected_window_between_dialogs(qapp, monkeypatch):
    from PyQt6.QtWidgets import QMainWindow
    from main_window import KefuHelperApp
    from widgets import stats_ai_dialogs as dialogs

    window = QMainWindow()
    window.data, window.group_order, window.settings = {}, [], {}
    window.floating_search = None
    window._ai_paste_target = None
    window._do_paste_text = lambda *args, **kwargs: None
    foreground = 21
    owner = (1, 2)
    seen = []
    monkeypatch.setattr(dialogs.win32gui, 'GetForegroundWindow', lambda: foreground)
    monkeypatch.setattr(dialogs.win32gui, 'IsIconic', lambda hwnd: False)
    monkeypatch.setattr(dialogs, '_external_window_title',
                        lambda hwnd: '测试聊天' if hwnd == 21 else '')
    monkeypatch.setattr(dialogs, '_window_owner', lambda hwnd: owner)
    monkeypatch.setattr(dialogs, 'get_focused_window', lambda *args: 22)
    monkeypatch.setattr(AIReplyDialog, 'isActiveWindow', lambda self: True)

    def select(dialog):
        nonlocal foreground
        dialog._select_paste_target()
        dialog._capture_paste_target()
        foreground = 0
        dialog._capture_paste_target()
        dialog.reject()

    monkeypatch.setattr(AIReplyDialog, 'exec', select)
    KefuHelperApp.open_ai_reply_dialog(window)
    monkeypatch.setattr(AIReplyDialog, 'exec', lambda dialog: seen.append(
        (dialog.target_hwnd, dialog.target_focus_hwnd, dialog.target_label.text())
    ))
    KefuHelperApp.open_ai_reply_dialog(window)
    owner = (3, 4)
    KefuHelperApp.open_ai_reply_dialog(window)
    assert seen == [(21, 22, '粘贴目标：测试聊天'), (None, None, '尚未选择聊天窗口')]
    assert window._ai_paste_target is None


def test_ai_copies_plain_draft_without_a_target(qapp):
    clipboard = qapp.clipboard()
    dialog = AIReplyDialog({}, [], {}, lambda *a, **kw: None)
    assert not dialog.copy_btn.isEnabled()
    dialog.reply_edit.setPlainText('  您好 <客户>\n第二行')
    assert dialog.copy_btn.isEnabled()
    dialog.show()
    dialog.copy_btn.click()
    assert clipboard.text() == '  您好 <客户>\n第二行'
    assert dialog.isVisible() and dialog.target_hwnd is None
    assert '草稿已复制' in dialog.status_label.text()
    dialog.close()
