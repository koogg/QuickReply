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
