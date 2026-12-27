import io
import json
from datetime import date, timedelta

import pytest

from services.ai_assistant import build_chat_messages, request_ai_reply
from services.ai_prompts import AI_PROMPT_TEMPLATES, DEFAULT_SYSTEM_PROMPT, resolve_system_prompt
from services.stats_service import clear_usage_stats, record_daily_send, summarize_usage
from services.ai_credentials import strip_credentials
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


@pytest.mark.parametrize('base_url, model', [
    ('https://api.example.com/v1', 'demo-model'),
    ('https://api.deepseek.com', 'deepseek-flash'),
])
def test_mocked_ai_request_sends_only_prompt_and_question(base_url, model):
    messages = build_chat_messages(' 什么时候发货？ ')
    assert messages == [
        {'role': 'system', 'content': DEFAULT_SYSTEM_PROMPT},
        {'role': 'user', 'content': '什么时候发货？'},
    ]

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
        seen['model'] = json.loads(req.data)['model']
        assert json.loads(req.data)['messages'] == messages
        return FakeResp(json.dumps({'choices': [{'message': {'content': '亲，48小时内发顺丰哦~'}}]}))

    reply, err = request_ai_reply(
        base_url, 'sk-secret', model, messages, opener=fake_opener,
    )
    assert err == ''
    assert reply == '亲，48小时内发顺丰哦~'
    assert seen == {
        'url': f'{base_url}/chat/completions',
        'auth': 'Bearer sk-secret',
        'model': model,
    }


def test_export_sanitizes_api_key_and_dialogs_render(qapp):
    from PyQt6.QtWidgets import QListWidget

    sanitized = strip_credentials({
        'theme': 'dark',
        'ai_api_key': 'sk-must-not-export',
        'ai_api_key_dpapi': 'must-not-export-either',
    })
    assert sanitized == {'theme': 'dark'}

    data = {'售前': [{'title': '发货', 'html_content': '<p>48小时发</p>', 'tags': [], 'use_count': 2}]}
    stats_dlg = UsageStatsDialog(data, ['售前'], {'usage_daily': {date.today().isoformat(): 2}})
    assert stats_dlg.summary_labels['total_sends'].text() == '2'
    stats_dlg.deleteLater()

    ai_dlg = AIReplyDialog({'ai_enabled': False}, lambda *a, **kw: None)
    assert ai_dlg.findChild(QListWidget) is None
    assert ai_dlg.prompt_edit.toPlainText() == DEFAULT_SYSTEM_PROMPT
    assert ai_dlg.prompt_combo.count() == 1 + len(AI_PROMPT_TEMPLATES)
    ai_dlg.prompt_combo.setCurrentIndex(ai_dlg.prompt_combo.findData('brief'))
    assert ai_dlg.prompt_edit.toPlainText() == AI_PROMPT_TEMPLATES[1][1]
    ai_dlg.deleteLater()

    settings_dlg = SettingsDialog({'ai_enabled': True})
    assert settings_dlg.ai_prompt_edit.toPlainText() == DEFAULT_SYSTEM_PROMPT
    settings_dlg.ai_template_combo.setCurrentIndex(2)
    assert settings_dlg.get_settings()['ai_system_prompt'] == AI_PROMPT_TEMPLATES[2][1]
    settings_dlg.deleteLater()


def test_legacy_builtin_prompt_updates_and_custom_prompt_stays():
    old_default = (
        '你是一名专业、热情的电商客服。请优先依据【本地话术库参考】回答客户问题；'
        '语气亲切自然、条理清晰、控制在2~4句话内；如涉及未给出的价格、库存或特殊承诺，'
        '请提示需要人工核实，不要编造信息。'
    )
    assert resolve_system_prompt(old_default) == DEFAULT_SYSTEM_PROMPT
    assert resolve_system_prompt(old_default + '请使用敬语。') == old_default + '请使用敬语。'


@pytest.mark.parametrize('stored, expected', [
    ({}, ('https://api.deepseek.com', 'deepseek-flash')),
    ({'ai_base_url': '', 'ai_model': ' '}, ('https://api.deepseek.com', 'deepseek-flash')),
    (
        {'ai_base_url': 'https://example.com/v1', 'ai_model': 'custom-model'},
        ('https://example.com/v1', 'custom-model'),
    ),
])
def test_ai_model_defaults_in_settings_and_generation(qapp, monkeypatch, stored, expected):
    from unittest.mock import Mock

    settings = {'ai_enabled': True, **stored}
    settings_dialog = SettingsDialog(settings)
    values = settings_dialog.get_settings()
    assert (settings_dialog.ai_base_url_edit.text(), settings_dialog.ai_model_edit.text()) == expected
    assert (values['ai_base_url'], values['ai_model']) == expected

    worker = Mock()
    monkeypatch.setattr('widgets.stats_ai_dialogs.AIReplyWorker', worker)
    monkeypatch.setattr('widgets.stats_ai_dialogs.read_api_key', lambda _: 'test-key')
    reply_dialog = AIReplyDialog(settings, lambda *args, **kwargs: None)
    reply_dialog.query_edit.setPlainText('测试问题')
    reply_dialog._generate_reply()
    base_url, api_key, model, _, _ = worker.call_args.args
    assert (base_url, model) == expected
    assert api_key == 'test-key'
    worker.return_value.start.assert_called_once()
    reply_dialog._worker = None
    reply_dialog.close()
    settings_dialog.close()


@pytest.mark.parametrize('auto_enter', [False, True])
def test_ai_delivery_without_dock_selects_target_and_preserves_draft(qapp, monkeypatch, auto_enter):
    from widgets import stats_ai_dialogs as dialogs
    from PyQt6.QtWidgets import QDialog

    calls = []
    dialog = AIReplyDialog({'send_mode': 'paste_only' if auto_enter else 'paste_and_enter'},
                           lambda html, **options: calls.append((html, options)))
    button = dialog.send_btn if auto_enter else dialog.fill_btn
    dialog.reply_edit.setPlainText('您好 <客户>\n第二行[分段]')
    dialog.show()
    button.click()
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
    button.click()
    assert dialog.result() == QDialog.DialogCode.Accepted and not calls
    qapp.processEvents()
    assert calls == [('<p>您好 &lt;客户&gt;</p><p>第二行[分段]</p>', {
        'target_hwnd': 21, 'target_focus_hwnd': 22,
        'auto_enter': auto_enter, 'normalize_legacy_breaks': False,
    })]


def test_closing_ai_dialog_during_request_keeps_thread_alive_until_completion(qapp, monkeypatch):
    import sys
    from threading import Event
    from PyQt6 import sip
    from PyQt6.QtCore import QEvent

    release_request = Event()

    def reply(*args):
        release_request.wait(4)
        return '模拟回复', ''

    monkeypatch.setattr('services.ai_assistant.request_ai_reply', reply)
    monkeypatch.setattr('widgets.stats_ai_dialogs.read_api_key', lambda _: 'test-key')
    dialog = AIReplyDialog({'ai_enabled': True}, lambda *args, **kwargs: None)
    dialog.show()
    dialog.query_edit.setPlainText('测试问题')
    dialog.generate_btn.click()
    worker = dialog._worker
    try:
        dialog.close()
        dialog.deleteLater()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert sip.isdeleted(dialog)
        assert worker.parent() is qapp and worker.isRunning()
    finally:
        release_request.set()
        assert worker.wait(4000)
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert sip.isdeleted(worker)
    errors = []
    monkeypatch.setattr(sys, 'excepthook', lambda _, error, __: errors.append(error))
    qapp.aboutToQuit.emit()
    assert not errors


def test_ai_paste_keeps_legacy_marker_as_literal_text():
    from widgets.paste_controller import PasteControllerMixin

    operations = PasteControllerMixin()._build_paste_operations(
        '<p>第一段[分段]第二段</p>', normalize_legacy_breaks=False,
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


def test_ai_draft_actions_require_text_and_close_without_delivering(qapp):
    calls = []
    dialog = AIReplyDialog({}, lambda *a, **kw: calls.append((a, kw)))
    layout = dialog.layout()
    bottom = layout.itemAt(layout.count() - 1).layout()
    buttons = [bottom.itemAt(i).widget() for i in range(1, bottom.count())]
    assert [button.text() for button in buttons] == ['填入', '发送', '关闭']
    assert not dialog.fill_btn.isEnabled() and not dialog.send_btn.isEnabled()
    dialog.reply_edit.setPlainText('   ')
    assert not dialog.fill_btn.isEnabled() and not dialog.send_btn.isEnabled()
    dialog.reply_edit.setPlainText('您好')
    assert dialog.fill_btn.isEnabled() and dialog.send_btn.isEnabled()
    assert not dialog.send_btn.autoDefault()
    dialog.show()
    buttons[-1].click()
    assert not dialog.isVisible() and not calls
