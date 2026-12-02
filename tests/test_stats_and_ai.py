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
