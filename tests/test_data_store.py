import json
import os

import pytest

from services.import_service import (
    IMPORT_CONFLICT_APPEND, IMPORT_CONFLICT_REPLACE, merge_imported_groups, merge_imported_settings,
)
from services.data_store import (
    CURRENT_SCHEMA_VERSION,
    DataValidationError,
    atomic_write_json,
    build_document,
    load_json_document,
    migrate_document,
    rotate_backups,
)
from widgets import data_manager


def test_imported_settings_preserve_local_keys_and_their_endpoint():
    incoming = {
        'theme': 'dark', 'dock_enabled': True, 'ai_base_url': 'https://incoming.example/v1',
        'ai_api_key': 'ignored', 'ai_api_key_dpapi': 'ignored',
    }
    current = {
        'dock_enabled': False, 'ai_base_url': 'https://local.example/v1',
        'ai_api_key_dpapi': 'local-credential',
    }
    assert merge_imported_settings(current, incoming) == {**current, 'theme': 'dark'}
    assert merge_imported_settings({}, incoming) == {
        'theme': 'dark', 'ai_base_url': 'https://incoming.example/v1',
    }
    assert 'theme' not in current


def test_migrate_legacy_api_key_and_redact_backups(tmp_path, monkeypatch):
    from services import ai_credentials as credentials

    monkeypatch.chdir(tmp_path)
    calls = []

    def encrypt(data, description, entropy, reserved, prompt, flags):
        calls.append((data, flags))
        return b'opaque-dpapi-blob'

    monkeypatch.setattr(credentials.win32crypt, 'CryptProtectData', encrypt)
    monkeypatch.setattr(credentials.win32crypt, 'CryptUnprotectData',
                        lambda *args: ('QuickReply AI', b'test-api-key'))

    class Manager(data_manager.DataManagerMixin):
        def refresh_group_list(self):
            pass

    manager = Manager()
    original = legacy_document()
    original['settings']['ai_api_key'] = 'test-api-key'
    (tmp_path / 'Date.json').write_text(json.dumps(original), encoding='utf-8')
    manager.load_data()
    settings = load_json_document('Date.json')['settings']
    assert manager.settings == settings and 'ai_api_key' not in settings
    assert credentials.read_api_key(settings) == 'test-api-key'
    assert calls == [(b'test-api-key', 1)]
    migration_snapshot, = (tmp_path / 'backup').glob('Date_snapshot_*.json')
    assert load_json_document(migration_snapshot)['settings'] == {'dock_enabled': False}
    assert manager.save_data() and len(calls) == 1
    path = manager._create_pre_action_snapshot()
    assert load_json_document(path)['settings'] == {'dock_enabled': False}

    manager.settings['ai_api_key'] = ''
    assert manager.save_data()
    assert load_json_document('Date.json')['settings'] == {'dock_enabled': False}


def test_api_key_crypto_failure_preserves_file_and_rejects_unreadable_data(tmp_path, monkeypatch):
    from services import ai_credentials as credentials

    monkeypatch.chdir(tmp_path)
    path = tmp_path / 'Date.json'
    original = legacy_document()
    original['settings']['ai_api_key'] = 'test-api-key'
    path.write_text(json.dumps(original), encoding='utf-8')
    before = path.read_bytes()
    warnings = []
    monkeypatch.setattr(data_manager.QMessageBox, 'warning', lambda *args: warnings.append(args[1:]))

    def fail(*args):
        raise credentials.WindowsError(2, 'CryptProtectData', 'test')

    monkeypatch.setattr(credentials.win32crypt, 'CryptProtectData', fail)

    class Manager(data_manager.DataManagerMixin):
        def refresh_group_list(self):
            pass

    manager = Manager()
    manager.load_data()
    assert not manager.save_data()
    assert path.read_bytes() == before
    assert len(warnings) == 2
    assert all('test-api-key' not in message for _, message in warnings)
    with pytest.raises(credentials.CredentialError):
        credentials.read_api_key({'ai_api_key_dpapi': 'bad token!'})


def legacy_document():
    return {
        'data': {
            '常用话术': [
                {
                    'html_content': '<p>您好</p>',
                    'tags': ['问候'],
                }
            ]
        },
        'group_order': ['常用话术'],
        'settings': {'dock_enabled': False},
    }


def test_legacy_document_migrates_without_changing_existing_fields():
    legacy = legacy_document()

    migrated = migrate_document(legacy)

    assert migrated['schema_version'] == CURRENT_SCHEMA_VERSION
    assert migrated['data'] == legacy['data']
    assert migrated['group_order'] == legacy['group_order']
    assert migrated['settings'] == legacy['settings']
    assert 'schema_version' not in legacy


def test_legacy_document_keeps_previous_missing_field_defaults():
    migrated = migrate_document({'data': {}})

    assert migrated == {
        'schema_version': CURRENT_SCHEMA_VERSION,
        'data': {},
        'group_order': [],
        'settings': {},
    }


@pytest.mark.parametrize(
    ('backup_time', 'backup_keep', 'expected_time', 'expected_keep'),
    [
        ('0:00', 1, '00:00', 1),
        ('23:59', '100', '23:59', 100),
        ('25:00', 'invalid', '12:00', 10),
        ('12:60', 1000, '12:00', 100),
        (None, 0, '12:00', 1),
    ],
)
def test_backup_settings_loaded_with_safe_values(
        tmp_path, monkeypatch, backup_time, backup_keep, expected_time, expected_keep):
    target = tmp_path / 'Date.json'
    target.write_text(json.dumps({'settings': {
        'backup_enabled': True,
        'backup_time': backup_time,
        'backup_keep': backup_keep,
        'other_setting': '保留',
    }}), encoding='utf-8')
    monkeypatch.setattr(data_manager, 'DATA_FILE', str(target))
    manager = data_manager.DataManagerMixin()
    manager.refresh_group_list = lambda: None
    original = target.read_bytes()

    manager.load_data()
    next_backup = manager._compute_next_backup_time()

    assert next_backup.strftime('%H:%M') == expected_time
    assert manager.settings['backup_keep'] == expected_keep
    assert manager.settings['other_setting'] == '保留'
    assert target.read_bytes() == original


def test_future_schema_is_rejected():
    document = legacy_document()
    document['schema_version'] = CURRENT_SCHEMA_VERSION + 1

    with pytest.raises(DataValidationError, match='高于当前程序支持'):
        migrate_document(document)


@pytest.mark.parametrize(
    ('field', 'value'),
    [
        ('data', []),
        ('group_order', {}),
        ('settings', []),
    ],
)
def test_invalid_top_level_shapes_are_rejected(field, value):
    document = {
        'schema_version': CURRENT_SCHEMA_VERSION,
        'data': {},
        'group_order': [],
        'settings': {},
    }
    document[field] = value

    with pytest.raises(DataValidationError):
        migrate_document(document)


def test_build_document_strips_runtime_pinyin_cache():
    document = build_document(
        {
            '常用话术': [
                {
                    'html_content': '<p>您好</p>',
                    'tags': [],
                    '_pinyin': {'sp': 'nh'},
                }
            ]
        },
        ['常用话术'],
        {},
    )

    assert document['schema_version'] == CURRENT_SCHEMA_VERSION
    assert '_pinyin' not in document['data']['常用话术'][0]


def test_atomic_write_round_trip_and_no_temp_file(tmp_path):
    target = tmp_path / 'Date.json'
    document = build_document(legacy_document()['data'], ['常用话术'], {})

    atomic_write_json(target, document)

    assert load_json_document(target) == document
    assert list(tmp_path.glob('.Date.json.*.tmp')) == []


def test_atomic_write_failure_preserves_original_file(tmp_path):
    target = tmp_path / 'Date.json'
    target.write_text('original', encoding='utf-8')
    document = {
        'schema_version': CURRENT_SCHEMA_VERSION,
        'data': {},
        'group_order': [],
        'settings': {'not_json_serializable': {1, 2}},
    }

    with pytest.raises(TypeError):
        atomic_write_json(target, document)

    assert target.read_text(encoding='utf-8') == 'original'
    assert list(tmp_path.glob('.Date.json.*.tmp')) == []


def test_data_manager_load_and_save_integrates_schema_and_atomic_writer(
        tmp_path, monkeypatch):
    target = tmp_path / 'Date.json'
    target.write_text(
        json.dumps(legacy_document(), ensure_ascii=False),
        encoding='utf-8',
    )
    monkeypatch.setattr(data_manager, 'DATA_FILE', str(target))

    class DummyManager(data_manager.DataManagerMixin):
        def refresh_group_list(self):
            self.refreshed = True

    manager = DummyManager()
    manager.load_data()
    manager.data['常用话术'][0]['_pinyin'] = {'sp': 'nh'}

    assert manager.refreshed is True
    assert manager.save_data() is True

    saved = json.loads(target.read_text(encoding='utf-8'))
    assert saved['schema_version'] == CURRENT_SCHEMA_VERSION
    assert saved['data'] == legacy_document()['data']


def test_rotate_backups_keeps_newest_files_and_ignores_other_names(tmp_path):
    created = []
    for index in range(4):
        path = tmp_path / f'Date_backup_2026080{index}_120000.json'
        path.write_text(str(index), encoding='utf-8')
        os.utime(path, (100 + index, 100 + index))
        created.append(path)
    unrelated = tmp_path / 'manual.json'
    unrelated.write_text('keep', encoding='utf-8')

    removed = rotate_backups(tmp_path, keep=2)

    assert set(map(os.path.abspath, removed)) == {
        os.path.abspath(created[0]),
        os.path.abspath(created[1]),
    }
    assert not created[0].exists()
    assert not created[1].exists()
    assert created[2].exists()
    assert created[3].exists()
    assert unrelated.exists()


def test_rotate_backups_never_removes_all_backups(tmp_path):
    backup = tmp_path / 'Date_backup_20260806_120000.json'
    backup.write_text('data', encoding='utf-8')

    rotate_backups(tmp_path, keep=0)

    assert backup.exists()


def test_build_document_rejects_invalid_group_order_type():
    with pytest.raises(DataValidationError, match='group_order'):
        build_document({}, 'not-a-list', {})


def test_failed_load_blocks_later_save_from_overwriting_source(
        tmp_path, monkeypatch):
    target = tmp_path / 'Date.json'
    target.write_text('{broken json', encoding='utf-8')
    original = target.read_text(encoding='utf-8')
    warnings = []
    monkeypatch.setattr(data_manager, 'DATA_FILE', str(target))
    monkeypatch.setattr(
        data_manager.QMessageBox,
        'warning',
        lambda *args: warnings.append(args),
    )

    class DummyManager(data_manager.DataManagerMixin):
        def refresh_group_list(self):
            pass

    manager = DummyManager()
    manager.load_data()
    manager.data = {'新分组': []}
    manager.group_order = ['新分组']

    assert manager._data_write_blocked is True
    assert manager.save_data() is False
    assert target.read_text(encoding='utf-8') == original
    assert len(warnings) == 2


def test_failed_load_blocks_media_cleanup(tmp_path, monkeypatch):
    target = tmp_path / 'Date.json'
    target.write_text('{broken json', encoding='utf-8')
    media = tmp_path / 'media_files' / 'files' / 'attachment.txt'
    media.parent.mkdir(parents=True)
    media.write_text('attachment', encoding='utf-8')
    trash = tmp_path / 'media_trash'
    monkeypatch.setattr(data_manager, 'DATA_FILE', str(target))
    monkeypatch.setattr(data_manager, 'MEDIA_BASE_DIR', str(media.parents[1]))
    monkeypatch.setattr(data_manager, 'TRASH_DIR', str(trash))
    monkeypatch.setattr(data_manager.QMessageBox, 'warning', lambda *_: None)
    monkeypatch.setattr(
        data_manager.QMessageBox, 'question',
        lambda *_: pytest.fail('加载失败时不应继续请求清理'),
    )
    manager = data_manager.DataManagerMixin()
    manager.refresh_group_list = lambda: None

    manager.load_data()
    manager._clean_unused_files()

    assert media.read_text(encoding='utf-8') == 'attachment'
    assert not trash.exists()


def test_import_merge_adds_different_groups_without_conflict_prompt():
    data, order, conflicts = merge_imported_groups(
        {'现有分组': [{'html_content': '<p>原内容</p>', 'tags': []}]},
        ['现有分组'],
        {'新分组': [{'html_content': '<p>新内容</p>', 'tags': []}]},
        ['新分组'],
    )

    assert conflicts == []
    assert order == ['现有分组', '新分组']
    assert list(data) == ['现有分组', '新分组']


def test_import_merge_replaces_same_name_and_keeps_other_groups():
    imported_entry = {'html_content': '<p>导入内容</p>', 'tags': ['新']}

    data, order, conflicts = merge_imported_groups(
        {
            '同名分组': [{'html_content': '<p>原内容</p>', 'tags': []}],
            '保留分组': [],
        },
        ['同名分组', '保留分组'],
        {'同名分组': [imported_entry], '新增分组': []},
        ['同名分组', '新增分组'],
        IMPORT_CONFLICT_REPLACE,
    )

    assert conflicts == ['同名分组']
    assert data['同名分组'] == [imported_entry]
    assert data['保留分组'] == []
    assert order == ['同名分组', '保留分组', '新增分组']


def test_import_merge_appends_same_name_in_original_order():
    original = {'html_content': '<p>原内容</p>', 'tags': []}
    imported = {'html_content': '<p>追加内容</p>', 'tags': []}

    data, order, conflicts = merge_imported_groups(
        {'同名分组': [original]},
        ['同名分组'],
        {'同名分组': [imported]},
        ['同名分组'],
        IMPORT_CONFLICT_APPEND,
    )

    assert conflicts == ['同名分组']
    assert data['同名分组'] == [original, imported]
    assert order == ['同名分组']


def test_import_cancel_keeps_memory_and_does_not_save(tmp_path, monkeypatch):
    imported_path = tmp_path / 'import.json'
    imported_path.write_text(
        json.dumps(
            build_document(
                {'同名分组': [{'html_content': '<p>导入</p>', 'tags': []}]},
                ['同名分组'],
                {},
            ),
            ensure_ascii=False,
        ),
        encoding='utf-8',
    )
    monkeypatch.setattr(
        data_manager.QFileDialog,
        'getOpenFileName',
        lambda *_: (str(imported_path), 'JSON文件 (*.json)'),
    )

    class DummyManager(data_manager.DataManagerMixin):
        def __init__(self):
            self.data = {
                '同名分组': [{'html_content': '<p>原内容</p>', 'tags': []}]
            }
            self.group_order = ['同名分组']
            self.settings = {}
            self.saved = False

        def _ask_import_conflict_strategy(self, conflicts):
            assert conflicts == ['同名分组']
            return None

        def save_data(self):
            self.saved = True
            return True

    manager = DummyManager()
    original_data = json.loads(json.dumps(manager.data, ensure_ascii=False))

    manager.import_data()

    assert manager.data == original_data
    assert manager.group_order == ['同名分组']
    assert manager.saved is False


def test_import_different_group_succeeds_without_conflict_prompt(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    imported_path = tmp_path / 'import-new-group.json'
    imported_path.write_text(
        json.dumps(
            build_document(
                {'新分组': [{'html_content': '<p>新内容</p>', 'tags': []}]},
                ['新分组'],
                {'custom_setting': '保留'},
            ),
            ensure_ascii=False,
        ),
        encoding='utf-8',
    )
    monkeypatch.setattr(
        data_manager.QFileDialog,
        'getOpenFileName',
        lambda *_: (str(imported_path), 'JSON文件 (*.json)'),
    )
    messages = []
    monkeypatch.setattr(
        data_manager.QMessageBox,
        'information',
        lambda *args: messages.append(args),
    )

    class DummyManager(data_manager.DataManagerMixin):
        def __init__(self):
            self.data = {'现有分组': []}
            self.group_order = ['现有分组']
            self.settings = {'trigger_type': 'double_press'}
            self.saved = False
            self.refreshed = []

        def _ask_import_conflict_strategy(self, _conflicts):
            raise AssertionError('不同名分组不应弹出冲突选择')

        def _save_document(self, data, order, settings):
            self.saved = True
            return True

        def refresh_group_list(self):
            self.refreshed.append('groups')

        def refresh_entry_list(self):
            self.refreshed.append('entries')

    manager = DummyManager()

    manager.import_data(include_settings=True)

    assert manager.saved is True
    assert manager.group_order == ['现有分组', '新分组']
    assert list(manager.data) == ['现有分组', '新分组']
    assert manager.settings == {
        'trigger_type': 'double_press',
        'custom_setting': '保留',
    }
    assert manager.refreshed == ['groups']
    assert '已新增 1 个分组' in messages[0][2]


@pytest.mark.parametrize('file_format', ['json', 'zip'])
def test_reply_migration_can_share_and_import_without_personal_settings(tmp_path, monkeypatch, file_format):
    from services.archive_service import inspect_backup_zip

    class Manager(data_manager.DataManagerMixin):
        def refresh_group_list(self):
            pass

        def refresh_entry_list(self):
            pass

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(data_manager.QMessageBox, 'information', lambda *args: None)
    monkeypatch.setattr(data_manager.QMessageBox, 'warning', lambda _, title, detail: pytest.fail(f'{title}: {detail}'))
    source_media = tmp_path / 'source_media'
    (source_media / 'files').mkdir(parents=True)
    (source_media / 'files' / 'guide.txt').write_bytes(b'sample attachment')
    monkeypatch.setattr(data_manager, 'MEDIA_BASE_DIR', source_media)
    source = Manager()
    source.data = {'售后/物流': [{'title': '物流指引', 'html_content': '<a href="files/guide.txt">指引</a>'}]}
    source.group_order = list(source.data)
    source.settings = {'theme': 'amber', 'dock_position': '底部', 'ai_api_key': 'test-credential'}
    share_path = tmp_path / f'share.{file_format}'
    backup_path = tmp_path / f'backup.{file_format}'
    targets = iter([share_path, backup_path])
    monkeypatch.setattr(data_manager.QFileDialog, 'getSaveFileName', lambda *args: (str(next(targets)), ''))
    export = source.export_data if file_format == 'json' else source.export_zip_data
    export()
    export(include_settings=True)
    assert source.settings['ai_api_key'] == 'test-credential'

    target_media = tmp_path / 'target_media'
    if file_format == 'json':
        shared = load_json_document(share_path)
        backed_up = load_json_document(backup_path)
    else:
        shared, media = inspect_backup_zip(share_path, target_media)
        backed_up, _ = inspect_backup_zip(backup_path, target_media)
        assert set(media) == {'files/guide.txt'}
    assert shared['settings'] == {}
    assert shared['data'] == source.data and shared['group_order'] == source.group_order
    assert backed_up['settings'] == {'theme': 'amber', 'dock_position': '底部'}

    receiver = Manager()
    receiver.data = {'本机话术': []}
    receiver.group_order = list(receiver.data)
    local = {'theme': 'dark', 'dock_position': '右侧', 'trigger_key': '<ctrl>+<f9>',
             'ai_api_key_dpapi': 'local-credential', 'custom_preference': True}
    receiver.settings = local.copy()
    assert receiver.save_data()
    monkeypatch.setattr(data_manager, 'MEDIA_BASE_DIR', target_media)
    monkeypatch.setattr(data_manager.QFileDialog, 'getOpenFileName', lambda *args: (str(backup_path), ''))
    load = receiver.import_data if file_format == 'json' else receiver.import_zip_data
    load()
    saved = load_json_document('Date.json')
    assert receiver.settings == saved['settings'] == local
    assert receiver.data == saved['data'] == {'本机话术': [], **source.data}
    restored_attachment = target_media / 'files' / 'guide.txt'
    if file_format == 'zip':
        assert restored_attachment.read_bytes() == b'sample attachment'
    else:
        assert not restored_attachment.exists()

    monkeypatch.setattr(receiver, '_ask_import_conflict_strategy', lambda _: IMPORT_CONFLICT_REPLACE)
    load(include_settings=True)
    assert receiver.settings == load_json_document('Date.json')['settings'] == {**local, 'theme': 'amber'}


def test_delete_history_dialog_requires_confirmation_and_updates_the_list(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QDialog, QListWidget, QMainWindow, QPushButton

    class Manager(QMainWindow, data_manager.DataManagerMixin):
        pass

    backups = tmp_path / 'backup'
    backups.mkdir()
    selected = backups / 'selected.json'
    selected.write_bytes(b'backup')
    monkeypatch.setattr(data_manager, 'BACKUP_DIR', backups)
    answers = iter([data_manager.QMessageBox.StandardButton.No, data_manager.QMessageBox.StandardButton.Yes])

    def confirm(_parent, _title, message, _buttons, default):
        assert selected.name in message
        assert default == data_manager.QMessageBox.StandardButton.No
        return next(answers)

    def inspect(dialog):
        listing = dialog.findChild(QListWidget)
        buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
        buttons['删除所选备份'].click()
        assert listing.count() == 1 and selected.is_file()
        buttons['删除所选备份'].click()
        assert listing.count() == 0 and not selected.exists()
        assert (backups / '已删除' / selected.name).read_bytes() == b'backup'
        assert not buttons['删除所选备份'].isEnabled()
        assert not buttons['恢复所选备份'].isEnabled()

    monkeypatch.setattr(data_manager.QMessageBox, 'question', confirm)
    monkeypatch.setattr(QDialog, 'exec', inspect)
    window = Manager()
    window.open_backup_restore_dialog()
    window.deleteLater()


def test_json_write_stream_fallback_matches_small_document(tmp_path, monkeypatch):
    from services import data_store
    doc = build_document({'组': [{'html_content': '测试'}]}, ['组'], {})
    assert data_store._large_document({'组': [{'html_content': 'x' * (8 * 1024 * 1024)}]})
    target = tmp_path / 'copy.json'
    atomic_write_json(target, doc)
    expected = target.read_bytes()
    monkeypatch.setattr(data_store, '_large_document', lambda data: True)
    atomic_write_json(target, doc)
    assert target.read_bytes() == expected
