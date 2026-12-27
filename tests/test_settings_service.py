from unittest.mock import MagicMock

import pytest

from services.data_store import migrate_document
from services.import_service import merge_imported_settings, restore_settings
from services.settings_service import changed_groups, normalize_settings, valid_ai_url
from services import startup


def test_valid_settings_and_missing_fields_are_preserved():
    assert normalize_settings({}) == {}
    values = {
        'theme': 'berry', 'list_font_size': 16, 'dock_position': '底部',
        'dock_width': 150, 'dock_height': 1600, 'trigger_type': 'keyboard',
        'ai_base_url': 'http://localhost:8000/v1', 'ai_enabled': True,
        'send_mode': 'paste_and_enter', 'custom': {'keep': 1},
        'usage_daily': {'2024-02-29': 0},
    }
    assert normalize_settings(values) == values
    assert normalize_settings({'list_font_size': '12'}) == {'list_font_size': 12}


def test_load_normalizes_bad_settings_without_mutating_raw():
    raw = {
        'theme': [], 'list_font_size': 90, 'dock_width': True, 'dock_height': -1,
        'trigger_type': 'bad', 'send_mode': 'bad', 'dock_position': None,
        'startup_enabled': 'false', 'restore_clipboard_after_paste': 1,
        'usage_daily': {'2026-12-01': 2, '2026-12-02': True, '2026-12-03': -3,
                        '2026-02-29': 5, '20261204': 1},
    }
    actual = migrate_document({'settings': raw})['settings']
    assert actual == {
        'theme': 'light', 'list_font_size': 16, 'dock_width': 260, 'trigger_type': 'double_press',
        'send_mode': 'paste_only', 'dock_position': '右侧', 'startup_enabled': False,
        'restore_clipboard_after_paste': False, 'usage_daily': {'2026-12-01': 2},
    }
    assert raw['dock_height'] == -1 and len(raw['usage_daily']) == 5
    assert normalize_settings(actual) == actual


@pytest.mark.parametrize('url', ['file:///tmp', 'https://', 'https://[bad', 'https://a:99999',
                                 'https://user@host', 'http://a b/', [], 0])
def test_bad_endpoint_disables_ai(url):
    assert not valid_ai_url(url)
    settings = normalize_settings({'ai_enabled': True, 'ai_base_url': url})
    assert not settings['ai_enabled']
    if isinstance(url, str):
        assert settings['ai_base_url'] == url


def test_only_changed_runtime_groups_are_applied():
    assert changed_groups({}, {'usage_daily': {}, 'unknown': 1}) == set()
    assert changed_groups({}, {'dock_height': 220, 'list_font_size': 10}) == {'dock', 'appearance'}
    assert changed_groups({}, {'trigger_type': 'mouse', 'backup_time': '12:00', 'startup_enabled': True}) == {
        'hotkey', 'backup', 'startup',
    }


def test_import_and_restore_have_different_local_preferences():
    local = {'dock_width': 200, 'ai_api_key_dpapi': 'local', 'ai_base_url': 'https://local'}
    incoming = {'dock_width': 400, 'ai_api_key': 'other', 'ai_base_url': 'https://other'}
    assert merge_imported_settings(local, incoming) == local
    assert restore_settings(local, incoming) == {**local, 'dock_width': 400}
    assert incoming['ai_base_url'] == 'https://other'


@pytest.mark.parametrize('enabled', [False, True])
def test_startup_closes_registry_handle(monkeypatch, enabled):
    registry = MagicMock()
    monkeypatch.setattr(startup, 'winreg', registry)
    monkeypatch.setattr(startup.sys, 'frozen', True, raising=False)
    registry.DeleteValue.side_effect = FileNotFoundError
    startup.configure_startup(enabled)
    handle = registry.OpenKey.return_value.__enter__.return_value
    if enabled:
        registry.SetValueEx.assert_called_once_with(
            handle, 'QuickReply', 0, registry.REG_SZ, f'"{startup.sys.executable}"')
    else:
        registry.DeleteValue.assert_called_once_with(handle, 'QuickReply')
    registry.OpenKey.return_value.__exit__.assert_called_once()
