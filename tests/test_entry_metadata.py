import pytest
from PyQt6.QtWidgets import QMainWindow

import utils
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
    assert utils.get_entry_preview(entry, 4) == '售后退款...'
    variants = {
        '请先核对订单号': ('qxhdddh', 'qingxianheduidingdanhao'),
        '售后退款指南': ('shtkzn', 'shouhoutuikuanzhinan'),
        '常规': ('cg', 'changgui'),
    }
    monkeypatch.setattr(utils, 'PINYIN_AVAILABLE', True)
    monkeypatch.setattr(utils, 'get_pinyin_variants', lambda text: variants.get(text, ('', '')))

    assert utils.entry_matches(entry, '退款指南')
    assert utils.entry_matches(entry, 'shtkzn')
    assert utils.entry_matches(entry, 'shouhoutuikuan')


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
    assert window.entry_list.item(1).data(EntryDelegate.PREVIEW) == '高频话术'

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
