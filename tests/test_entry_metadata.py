import pytest
from PyQt6.QtWidgets import QMainWindow

from services import search_service
from main_window import KefuHelperApp
from services.data_store import DataValidationError, build_document, migrate_document
from widgets.editor import RichHuashuEditDialog
from widgets.entry_delegate import EntryDelegate


class MetadataTestWindow(KefuHelperApp):
    def __init__(self):
        QMainWindow.__init__(self)
        self.data = {}
        self.group_order = []
        self.settings = {}
        self.init_ui()


def test_entry_metadata_validation_accepts_optional_fields_and_rejects_bad_types():
    valid = build_document(
        {
            '客服': [
                {
                    'id': 'abc123',
                    'title': '发货时效',
                    'color': '#285b79',
                    'pinned': True,
                    'use_count': 3,
                    'last_used_at': '2026-12-02T10:00:00',
                    'html_content': '<p>48小时内发货</p>',
                    'tags': ['物流'],
                }
            ]
        },
        ['客服'],
        {},
    )
    assert migrate_document(valid)['data']['客服'][0]['title'] == '发货时效'

    for bad_field, bad_val in [
        ('title', 123),
        ('color', ['red']),
        ('pinned', 'yes'),
        ('use_count', -1),
        ('use_count', True),
        ('last_used_at', 100),
    ]:
        bad_doc = {
            'schema_version': 1,
            'data': {'客服': [{'html_content': '<p>hi</p>', 'tags': [], bad_field: bad_val}]},
            'group_order': ['客服'],
            'settings': {},
        }
        with pytest.raises(DataValidationError):
            migrate_document(bad_doc)


def test_title_preview_and_search_with_pinyin(monkeypatch):
    entry = {
        'title': '售后退款指南',
        'html_content': '<p>请先核对订单号</p>',
        'tags': ['常规'],
    }
    assert search_service.get_entry_preview(entry, 4) == '售后退款...'
    variants = {
        '请先核对订单号': ('qxhdddh', 'qingxianheduidingdanhao'),
        '售后退款指南': ('shtkzn', 'shouhoutuikuanzhinan'),
        '常规': ('cg', 'changgui'),
    }
    monkeypatch.setattr(search_service, 'PINYIN_AVAILABLE', True)
    monkeypatch.setattr(search_service, 'get_pinyin_variants', lambda text: variants.get(text, ('', '')))

    assert search_service.entry_matches(entry, '退款指南')
    assert search_service.entry_matches(entry, 'shtkzn')
    assert search_service.entry_matches(entry, 'shouhoutuikuan')


def test_editor_exposes_title_color_and_pinned(qapp):
    from config import ENTRY_COLORS

    non_empty_colors = [c for c, _ in ENTRY_COLORS if c]
    assert len(set(non_empty_colors)) == len(non_empty_colors) == 20

    dialog = RichHuashuEditDialog(
        '<p>正文</p>', ['标签1'],
        title='常用问候', color='#00838f', pinned=True,
    )
    assert dialog.color_combo.count() == 21
    assert dialog.color_combo.findData('#a78bfa') >= 0
    assert dialog.get_title() == '常用问候'
    assert dialog.get_color() == '#00838f'
    assert dialog.is_pinned() is True
    dialog.deleteLater()


def test_favorite_filter_sorts_pinned_and_used_entries_and_records_usage(qapp, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    window = MetadataTestWindow()
    window.group_order = ['售前', '售后']
    window.data = {
        '售前': [
            {'title': '普通话术', 'html_content': '<p>A</p>', 'tags': [], 'pinned': False, 'use_count': 0},
            {'title': '高频话术', 'html_content': '<p>B</p>', 'tags': [], 'pinned': False, 'use_count': 5, 'last_used_at': '2026-12-01T10:00:00'},
        ],
        '售后': [
            {'title': '置顶话术', 'html_content': '<p>C</p>', 'tags': [], 'pinned': True, 'use_count': 1, 'color': '#c62828'},
        ],
    }
    window.refresh_group_list()

    window.favorite_filter_btn.setChecked(True)
    qapp.processEvents()
    assert window.entry_list.count() == 2
    assert window.entry_list.item(0).data(EntryDelegate.PREVIEW) == '置顶话术'
    assert window.entry_list.item(0).data(EntryDelegate.PINNED) is True
    assert window.entry_list.item(0).data(EntryDelegate.COLOR) == '#c62828'
    assert tuple(window.entry_list.item(0).data(EntryDelegate.MARK_LABEL)) == ('置顶话术', '')
    assert window.entry_list.item(0).data(EntryDelegate.BODY_PREVIEW) == 'C'
    assert window.entry_list.item(1).data(EntryDelegate.PREVIEW) == '高频话术'
    assert window.entry_list.item(1).data(EntryDelegate.MARK_LABEL) is None

    window.record_entry_usage('售前', 0)
    assert window.data['售前'][0]['use_count'] == 1
    assert window.entry_list.count() == 3

    window.deleteLater()
    qapp.processEvents()


def test_move_selected_rows_keeps_relative_order_and_rejects_boundaries():
    from services.entry_management import move_selected_rows

    entries = ['a', 'b', 'c', 'd', 'e']
    assert move_selected_rows(entries, [3, 1], -1) == (['b', 'a', 'd', 'c', 'e'], [0, 2])
    assert move_selected_rows(entries, [1, 2], 1) == (['a', 'd', 'b', 'c', 'e'], [2, 3])
    assert entries == ['a', 'b', 'c', 'd', 'e']
    for positions, offset in (([0, 2], -1), ([2, 4], 1), ([5], -1), ([], 1), ([2], 0)):
        assert move_selected_rows(entries, positions, offset) is None


def test_transfer_entries_keeps_target_items_and_rejects_stale_selection():
    from services.entry_management import transfer_entries

    data = {'甲': [{'title': '移动'}], '乙': [{'title': '保留'}]}
    order = list(data)
    assert transfer_entries(data, order, {'乙': {0}}, '乙', copy_entries=False) is None
    updated, selected = transfer_entries(data, order, {'乙': {0}, '甲': {0}}, '乙', copy_entries=False)
    assert selected == {1}
    assert updated == {'甲': [], '乙': [data['乙'][0], data['甲'][0]]}
    assert data['甲'] == [{'title': '移动'}]
    with pytest.raises(ValueError, match='目标分组不存在'):
        transfer_entries(data, order, {'甲': {0}}, '丙', copy_entries=False)
    with pytest.raises(ValueError, match='所选话术已变化'):
        transfer_entries(data, order, {'甲': {0, 1}}, '乙', copy_entries=True)


def test_search_menu_moves_and_copies_entries_after_atomic_save(qapp, tmp_path, monkeypatch):
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QInputDialog, QMenu, QMessageBox
    from services.data_store import load_json_document

    monkeypatch.chdir(tmp_path)
    window = MetadataTestWindow()
    target = '售后/归档'
    marked = {
        'id': 'original', 'title': '测试甲', 'tags': ['库存'], 'color': '#2e7d32', 'pinned': True,
        'html_content': '<img src="media_files/sample.png">', 'use_count': 2,
        'last_used_at': '2026-12-02T10:00:00', 'shortcut_order': 0, 'hotkey': 'F1',
    }
    original = {'甲': [marked], '乙': [{'title': '测试乙'}], target: [{'title': '已有话术'}]}
    assert window._commit_groups(original, list(original))
    saved_original = load_json_document('Date.json')['data']
    window.refresh_group_list('甲')
    window.search_edit.setText('测试')
    for row in range(window.entry_list.count()):
        window.entry_list.item(row).setSelected(True)

    def move(menu, _pos):
        action = next(action for action in menu.actions() if action.text() == '移动到分组…')
        assert action.isEnabled()
        action.trigger()

    def choose(parent, title, label, groups, default, editable):
        assert target in groups and not editable
        assert '2 条话术' in label
        return target, True

    monkeypatch.setattr(QMenu, 'exec', move)
    monkeypatch.setattr(QInputDialog, 'getItem', choose)
    with monkeypatch.context() as patch:
        patch.setattr(window, '_create_pre_action_snapshot', lambda: None)
        patch.setattr(window, '_save_document', lambda *args: pytest.fail('快照失败后仍尝试保存'))
        patch.setattr(QMessageBox, 'warning', lambda *args: None)
        window._entry_actions_menu(QPoint())
    with monkeypatch.context() as patch:
        patch.setattr(window, '_save_document', lambda *args: False)
        window._entry_actions_menu(QPoint())
    assert window.data is original and load_json_document('Date.json')['data'] == saved_original
    assert window.search_edit.text() == '测试'
    assert window._selected_entry_positions() == {'甲': {0}, '乙': {0}}

    window._entry_actions_menu(QPoint())
    assert window.get_current_group() == target and not window.search_edit.text()
    assert window._selected_entry_positions() == {target: {1, 2}}
    assert window.data['甲'] == window.data['乙'] == []
    assert window.data[target][1:] == [marked, {'title': '测试乙'}]
    moved_data = load_json_document('Date.json')['data']
    assert moved_data == {'甲': [], '乙': [], target: [*saved_original[target], *saved_original['甲'], *saved_original['乙']]}
    snapshots = list((tmp_path / 'backup').glob('*.json'))
    assert len(snapshots) == 2
    assert all(load_json_document(path)['data'] == saved_original for path in snapshots)

    def copy(menu, _pos):
        next(action for action in menu.actions() if action.text() == '复制到分组…').trigger()

    monkeypatch.setattr(QMenu, 'exec', copy)
    window._entry_actions_menu(QPoint())
    copied = window.data[target][3]
    assert copied['id'] and copied['id'] != marked['id']
    assert copied['tags'] is not marked['tags']
    assert {key: value for key, value in copied.items() if key != 'id'} == {
        key: marked[key] for key in ('title', 'tags', 'color', 'pinned', 'html_content')
    }
    assert window._selected_entry_positions() == {target: {3, 4}}
    assert load_json_document('Date.json')['data'][target] == [*moved_data[target], *window.data[target][3:]]
    window.deleteLater()


def test_batch_edit_and_move_save_once_and_keep_selection(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QDialog
    from services.data_store import load_json_document
    from widgets.entry_actions import BatchEntryDialog

    monkeypatch.chdir(tmp_path)
    window = MetadataTestWindow()
    original = [{'html_content': f'条目{i}', 'tags': ['原标签']} for i in range(5)]
    assert window._commit_groups({'甲': original, '乙': [{'html_content': '乙组'}]}, ['甲', '乙'])
    window.refresh_group_list('甲')
    for row in (1, 3):
        window.entry_list.item(row).setSelected(True)

    def edit(dialog):
        assert '2 条话术' in dialog.windowTitle()
        dialog.color_combo.setCurrentIndex(dialog.color_combo.findData('#2e7d32'))
        dialog.tags_edit.setText('原标签，新增,新增')
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(BatchEntryDialog, 'exec', edit)
    save = window._save_document
    writes = []

    def tracked_save(*args):
        writes.append(True)
        return save(*args)

    monkeypatch.setattr(window, '_save_document', tracked_save)
    window._edit_selected_entries()
    assert len(writes) == 1
    snapshot, = (tmp_path / 'backup').glob('Date_snapshot_*.json')
    assert load_json_document(snapshot)['data']['甲'] == original
    assert window._selected_entry_positions() == {'甲': {1, 3}}
    for i, entry in enumerate(window.data['甲']):
        assert entry['tags'] == (['原标签', '新增'] if i in (1, 3) else ['原标签'])
        assert entry.get('color') == ('#2e7d32' if i in (1, 3) else None)

    with monkeypatch.context() as patch:
        patch.setattr(window, '_create_pre_action_snapshot', lambda: None)
        patch.setattr('main_window.QMessageBox.warning', lambda *args: None)
        window._move_entry(-1)
        assert len(writes) == 1 and window._selected_entry_positions() == {'甲': {1, 3}}

    window._move_entry(-1)
    assert len(writes) == 2
    assert [entry['html_content'] for entry in window.data['甲']] == ['条目1', '条目0', '条目3', '条目2', '条目4']
    assert window._selected_entry_positions() == {'甲': {0, 2}}
    assert not window.move_up_btn.isEnabled()
    assert load_json_document('Date.json')['data'] == window.data

    window.search_edit.setText('组')
    window.data['甲'][0]['title'] = '甲组'
    window.refresh_entry_list()
    for row in range(window.entry_list.count()):
        window.entry_list.item(row).setSelected(True)
    assert window._selected_entry_positions() == {'甲': {0}, '乙': {0}}
    assert not window.move_up_btn.isEnabled() and not window.move_down_btn.isEnabled()
    window.deleteLater()


@pytest.mark.parametrize('rows', [(0,), (0, 2)])
def test_delete_entries_saves_without_snapshot(qapp, tmp_path, monkeypatch, rows):
    from PyQt6.QtWidgets import QMessageBox
    from services.data_store import load_json_document

    monkeypatch.chdir(tmp_path)
    window = MetadataTestWindow()
    original = {'甲': [{'title': '测试甲'}, {'title': '测试保留'}], '乙': [{'title': '测试乙'}]}
    assert window._commit_groups(original, ['甲', '乙'])
    window.search_edit.setText('测试')
    for row in rows:
        window.entry_list.item(row).setSelected(True)

    prompts = []
    def confirm(parent, title, message, buttons):
        prompts.append(message)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, 'question', confirm)
    with monkeypatch.context() as patch:
        patch.setattr(window, '_save_document', lambda *args: False)
        window.del_entry_btn.click()
        assert window.data == load_json_document('Date.json')['data'] == original
        assert len(window.entry_list.selectedItems()) == len(rows)

    window.del_entry_btn.click()
    expected = {'甲': [{'title': '测试保留'}], '乙': [] if len(rows) == 2 else original['乙']}
    assert window.data == load_json_document('Date.json')['data'] == expected
    assert len(prompts) == 2 and prompts[0] == prompts[1]
    assert ('2 条话术' if len(rows) == 2 else '该话术') in prompts[0]
    assert not (tmp_path / 'backup').exists()
    window.deleteLater()


def test_shortcuts_can_be_added_reordered_removed_and_reloaded(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QDialog
    from services.data_store import load_json_document
    from services.entry_management import ordered_shortcuts
    from widgets.entry_actions import ShortcutOrderDialog

    monkeypatch.chdir(tmp_path)
    window = MetadataTestWindow()
    assert window._commit_groups({'甲': [{'title': title} for title in ('你好', '稍等', '谢谢')]}, ['甲'])
    window.refresh_group_list()
    for row in range(3):
        window.entry_list.item(row).setSelected(True)
    window._add_selected_shortcuts()
    window._add_selected_shortcuts()
    assert len(ordered_shortcuts(window.data, window.group_order)) == 3

    def arrange(dialog):
        dialog.items.setCurrentRow(2)
        dialog._move(-1)
        dialog._move(-1)
        dialog.items.setCurrentRow(1)
        dialog._remove()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ShortcutOrderDialog, 'exec', arrange)
    window._manage_shortcuts()
    document = load_json_document('Date.json')
    shortcuts = ordered_shortcuts(document['data'], document['group_order'])
    assert [entry['title'] for _, _, entry in shortcuts] == ['谢谢', '稍等']
    assert document['data']['甲'][0] == {'title': '你好'}
    assert document['schema_version'] == 1
    window.deleteLater()


@pytest.mark.parametrize('rank', [-1, True, '0'])
def test_invalid_shortcut_order_is_rejected(rank):
    with pytest.raises(DataValidationError, match='shortcut_order'):
        build_document({'甲': [{'shortcut_order': rank}]}, ['甲'], {})


def test_emoji_survives_editor_html_and_paste_text(qapp, monkeypatch, tmp_path):
    from widgets.paste_controller import PasteControllerMixin

    monkeypatch.chdir(tmp_path)
    text = '您好 😊 👍🏽 👩‍💻'
    dialog = RichHuashuEditDialog()
    dialog.content_edit.insertPlainText(text)
    operations = PasteControllerMixin()._build_paste_operations(dialog.get_html_content())
    assert len(operations) == 1 and operations[0][-1] == text
    dialog.deleteLater()
