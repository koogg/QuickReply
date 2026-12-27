"""提示词模板的编辑、跨窗口保存和历史兼容。"""
from unittest.mock import Mock

import pytest
from PyQt6.QtWidgets import QInputDialog, QMainWindow, QMessageBox

from main_window import KefuHelperApp
from services.ai_prompts import (
    BUILTINS, CUSTOM, DEFAULT_ID, _PREVIOUS_TEMPLATES, load_prompts, prompt_settings,
)
from services.data_store import load_json_document
from services.import_service import merge_imported_settings
from widgets.settings_dialog import SettingsDialog
from widgets.stats_ai_dialogs import AIReplyDialog


def select(combo, key):
    index = combo.findData(key)
    assert index >= 0
    combo.setCurrentIndex(index)


@pytest.mark.parametrize('key,old', list(zip(BUILTINS, _PREVIOUS_TEMPLATES)))
def test_old_builtin_upgrades_only_exact_matches(key, old):
    selected, texts = load_prompts({'ai_system_prompt': old[1]})
    assert selected == key and texts[key] == BUILTINS[key]
    edited = old[1] + '请用敬语。'
    selected, texts = load_prompts({'ai_system_prompt': edited})
    assert selected == CUSTOM and texts[CUSTOM] == edited


def test_invalid_prompt_metadata():
    selected, texts = load_prompts({
        'ai_prompt_template': [], 'ai_prompt_overrides': {'standard': 9, 'brief': '  '},
        'ai_system_prompt': None,
    })
    assert selected == DEFAULT_ID and texts[DEFAULT_ID] == BUILTINS[DEFAULT_ID]
    assert texts['brief'] == BUILTINS['brief']


def test_settings_edit_switch_reopen_reset_and_cancel(qapp):
    dlg = SettingsDialog({'ai_enabled': True})
    edited = {}
    for key in [*BUILTINS, CUSTOM]:
        select(dlg.ai_template_combo, key)
        edited[key] = f'只使用模板 {key} 的回复规则。'
        dlg.ai_prompt_edit.setPlainText(edited[key])
        assert dlg.ai_template_combo.currentData() == key
    select(dlg.ai_template_combo, 'aftersales')
    assert dlg.ai_prompt_edit.toPlainText() == edited['aftersales']
    values = dlg.get_settings()
    assert values['ai_system_prompt'] == edited['aftersales']
    assert values['ai_prompt_overrides'] == edited
    dlg.deleteLater()

    reopened = SettingsDialog(values)
    assert reopened.ai_template_combo.currentData() == 'aftersales'
    reopened.reset_prompt_btn.click()
    assert reopened.ai_prompt_edit.toPlainText() == BUILTINS['aftersales']
    assert 'aftersales' not in reopened.get_settings()['ai_prompt_overrides']
    select(reopened.ai_template_combo, 'brief')
    assert reopened.ai_prompt_edit.toPlainText() == edited['brief']
    reopened.reject()
    assert values['ai_prompt_overrides'] == edited
    reopened.deleteLater()


def test_custom_copy_preserves_original_and_requires_confirmation(qapp, monkeypatch):
    from services.ai_prompts import PROMPT_NAMES
    dlg = SettingsDialog({'ai_system_prompt': '旧版本微调内容', 'ai_enabled': True,
                          'ai_prompt_overrides': {'brief': '已有修改'}})
    monkeypatch.setattr(QInputDialog, 'getItem', lambda *_: (PROMPT_NAMES['brief'], True))
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.StandardButton.No)
    dlg.copy_prompt_btn.click()
    assert dlg.ai_template_combo.currentData() == CUSTOM
    assert dlg.get_settings()['ai_prompt_overrides']['brief'] == '已有修改'
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.StandardButton.Yes)
    dlg.copy_prompt_btn.click()
    assert dlg.ai_template_combo.currentData() == 'brief'
    assert dlg.get_settings()['ai_prompt_overrides'] == {'brief': '旧版本微调内容', CUSTOM: '旧版本微调内容'}
    dlg.deleteLater()


def test_reply_save_only_selected_template_and_use_it_in_request(qapp, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    window = KefuHelperApp.__new__(KefuHelperApp)
    QMainWindow.__init__(window)
    window.data, window.group_order = {}, []
    window.floating_search = window._ai_paste_target = None
    window.settings = {'ai_enabled': True, 'theme': 'teal'}
    saved = '按实际进度回复，不承诺到货日期。'

    def edit(dlg):
        dlg.toggle_prompt_btn.click()
        dlg.prompt_edit.setPlainText('临时微调')
        select(dlg.prompt_combo, 'brief')
        dlg.prompt_edit.setPlainText(saved)
        dlg.save_prompt_btn.click()
        assert not dlg.save_prompt_btn.isEnabled()
        select(dlg.prompt_combo, DEFAULT_ID)
        assert dlg.prompt_edit.toPlainText() == '临时微调'
        dlg.reject()

    monkeypatch.setattr(AIReplyDialog, 'exec', edit)
    window.open_ai_reply_dialog()
    settings = load_json_document('Date.json')['settings']
    assert settings == window.settings
    assert settings['theme'] == 'teal'
    assert settings['ai_prompt_template'] == DEFAULT_ID
    assert settings['ai_prompt_overrides'] == {'brief': saved}
    assert settings['ai_system_prompt'] == BUILTINS[DEFAULT_ID]

    mock_worker = Mock()
    monkeypatch.setattr('widgets.stats_ai_dialogs.AIReplyWorker', mock_worker)
    monkeypatch.setattr('widgets.stats_ai_dialogs.read_api_key', lambda _: 'test')
    dlg = AIReplyDialog(settings, lambda *_: pytest.fail('不应自动发送'))
    assert dlg.prompt_combo.currentData() == DEFAULT_ID
    select(dlg.prompt_combo, 'brief')
    assert dlg.prompt_edit.toPlainText() == saved
    dlg.query_edit.setPlainText('什么时候能收到？')
    dlg._generate_reply()
    assert mock_worker.call_args.args[3] == [
        {'role': 'system', 'content': saved}, {'role': 'user', 'content': '什么时候能收到？'},
    ]
    dlg._worker = None
    dlg.deleteLater()
    window.deleteLater()


def test_failed_save_can_retry_without_changing_default(qapp):
    callback = Mock(side_effect=[False, True])
    dlg = AIReplyDialog({}, lambda *_: None, on_save_prompt=callback)
    dlg.prompt_edit.setPlainText('我的微调')
    dlg.save_prompt_btn.click()
    assert dlg.save_prompt_btn.isEnabled() and '失败' in dlg.prompt_note.text()
    assert dlg.prompt_edit.toPlainText() == '我的微调'
    dlg.save_prompt_btn.click()
    assert callback.call_args.args[0]['ai_system_prompt'] == '我的微调'
    assert not dlg.save_prompt_btn.isEnabled()
    dlg.deleteLater()


def test_import_legacy_custom_preserves_local_builtin_edits():
    current = prompt_settings('brief', {'brief': '简洁微调'})
    updated = merge_imported_settings(current, {'ai_system_prompt': '导入的自定义提示词'})
    selected, texts = load_prompts(updated)
    assert selected == CUSTOM and texts[CUSTOM] == '导入的自定义提示词'
    assert texts['brief'] == '简洁微调'
