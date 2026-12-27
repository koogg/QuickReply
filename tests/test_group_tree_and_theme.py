import pytest
from PyQt6.QtWidgets import QMainWindow

from main_window import KefuHelperApp
from services.group_tree import (
    delete_group_tree,
    format_group_display,
    insert_subgroup_order,
    move_group_block,
    ordered_groups,
    reparent_group_tree,
    rename_group_tree,
)
from widgets.theme import THEMES, apply_theme, current_theme_name


class SubGroupWindow(KefuHelperApp):
    def __init__(self):
        QMainWindow.__init__(self)
        self.data = {'售前': [{'html_content': '<p>您好</p>', 'tags': []}], '售后': []}
        self.group_order = ['售前', '售后']
        self.settings = {}
        self.init_ui()
        self.refresh_group_list()


def test_group_tree_operations():
    order = insert_subgroup_order(['售前', '售后'], '售前', '售前/物流')
    order = insert_subgroup_order(order, '售前', '售前/报价')
    assert order == ['售前', '售前/物流', '售前/报价', '售后']
    assert format_group_display('售前/物流', 2) == '  └ 物流 (2)'

    # 子分组在父组内移动
    moved_sub = move_group_block(order, '售前/报价', -1)
    assert moved_sub == ['售前', '售前/报价', '售前/物流', '售后']

    # 顶层分组连同其子分组整体移动
    moved_parent = move_group_block(order, '售前', 1)
    assert moved_parent == ['售后', '售前', '售前/物流', '售前/报价']

    data = {'售前': [], '售前/物流': [{'html_content': 'A', 'tags': []}], '售前/报价': [], '售后': []}
    renamed_data, renamed_order, new_name = rename_group_tree(data, order, '售前', '售前支持')
    assert new_name == '售前支持'
    assert renamed_order == ['售前支持', '售前支持/物流', '售前支持/报价', '售后']
    assert '售前支持/物流' in renamed_data and '售前/物流' not in renamed_data

    deleted_data, deleted_order, removed = delete_group_tree(renamed_data, renamed_order, '售前支持')
    assert deleted_order == ['售后']
    assert list(deleted_data.keys()) == ['售后']
    assert '售前支持/报价' in removed


def test_rename_rejects_slash_in_leaf():
    with pytest.raises(ValueError):
        rename_group_tree({'售前': []}, ['售前'], '售前', 'A/B')


def test_deep_branches_move_rename_and_delete_as_a_unit():
    paths = ['A', 'A/B', 'A/B/C', 'A/B/C/D', 'A/E', 'A/E/F', 'Z']
    data = {path: [] for path in paths}
    data['A/B/C/D'] = ['保留内容']
    assert move_group_block(paths, 'A/B', 1) == [
        'A', 'A/E', 'A/E/F', 'A/B', 'A/B/C', 'A/B/C/D', 'Z',
    ]
    renamed, order, name = rename_group_tree(data, paths, 'A/B/C', '新组')
    assert name == 'A/B/新组' and renamed['A/B/新组/D'] == ['保留内容']
    assert format_group_display('A/B/新组/D') == '      └ D'
    moved, order, name = reparent_group_tree(renamed, order, name, 'A/E/F')
    assert name == 'A/E/F/新组'
    assert order == ['A', 'A/B', 'A/E', 'A/E/F', name, f'{name}/D', 'Z']
    assert moved[f'{name}/D'] == ['保留内容']
    data, order, removed = delete_group_tree(moved, order, 'A/E')
    assert removed == {'A/E', 'A/E/F', name, f'{name}/D'}
    assert list(data) == order == ['A', 'A/B', 'Z']


def test_reparent_rejects_cycles_and_branch_collisions():
    data = {'A': [], 'A/B': [], 'Z': [], 'Z/A/孤立子组': []}
    for destination in ('A', 'A/B', 'Z', '缺失'):
        with pytest.raises(ValueError):
            reparent_group_tree(data, list(data), 'A', destination)
    assert list(data) == ['A', 'A/B', 'Z', 'Z/A/孤立子组']


def test_order_restores_contiguous_branches_and_allows_deep_paths():
    deep_path = '/'.join(['A', *('层' for _ in range(300))])
    assert ordered_groups([deep_path, 'Z', 'A', 'A/B', 'A']) == ['A', deep_path, 'A/B', 'Z']


def test_loaded_and_imported_deep_groups_stay_with_their_branch():
    from services.data_store import migrate_document
    from services.import_service import merge_imported_groups

    document = migrate_document({
        'data': {'A': [], 'Z': [], 'A/B': [], 'A/B/C': []},
        'group_order': ['A', 'Z', 'A/B'],
    })
    assert document['group_order'] == ['A', 'A/B', 'A/B/C', 'Z']
    _, order, _ = merge_imported_groups(
        document['data'], document['group_order'], {'A/B/C/D': []}, ['A/B/C/D'],
    )
    assert order == ['A', 'A/B', 'A/B/C', 'A/B/C/D', 'Z']


def test_deleting_deep_branch_requires_a_snapshot(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox
    from services.data_store import load_json_document

    monkeypatch.chdir(tmp_path)
    window = SubGroupWindow()
    original = {
        **window.data, '售前/物流': [],
        '售前/物流/时效': [{'html_content': '两天'}], '售前/物流/时效/节假日': [],
    }
    assert window._commit_groups(original, list(original))
    window.refresh_group_list('售前/物流')
    questions = []
    warnings = []

    def confirm(_parent, _title, message, _buttons):
        questions.append(message)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, 'question', confirm)
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: warnings.append(args))
    with monkeypatch.context() as patch:
        patch.setattr(window, '_create_pre_action_snapshot', lambda: None)
        window.delete_group()
        assert window.data == original and warnings

    window.delete_group()
    assert '2 个子分组' in questions[-1] and '1 条话术' in questions[-1]
    assert set(window.data) == {'售前', '售后'}
    snapshot, = (tmp_path / 'backup').glob('Date_snapshot_*.json')
    assert load_json_document(snapshot)['data'] == original
    window.deleteLater()


def test_data_management_sections_route_to_existing_actions(qapp, monkeypatch):
    from unittest.mock import Mock
    from PyQt6.QtWidgets import QCheckBox, QDialog, QGroupBox, QPushButton
    from widgets.settings_dialog import SettingsDialog

    actions = Mock()
    settings = SettingsDialog({}, parent_app=actions)
    def inspect(dialog):
        sections = dialog.findChildren(QGroupBox)
        assert [box.title() for box in sections] == ['ZIP（含图片和附件）', 'JSON（不含图片和附件）', '恢复与清理']
        include_settings = dialog.findChild(QCheckBox)
        assert not include_settings.isChecked()
        for section in sections:
            for button in section.findChildren(QPushButton):
                button.click()
        assert [call[0] for call in actions.mock_calls] == [
            'export_zip_data', 'import_zip_data', 'export_data', 'import_data',
            'open_backup_restore_dialog', '_clean_unused_files', 'open_trash_dialog',
        ]
        transfers = ('export_zip_data', 'import_zip_data', 'export_data', 'import_data')
        for name in transfers:
            getattr(actions, name).assert_called_once_with(include_settings=False)
        actions.open_backup_restore_dialog.assert_called_once_with(dialog)
        actions.open_trash_dialog.assert_called_once_with(dialog)
        include_settings.setChecked(True)
        for section in sections[:2]:
            for button in section.findChildren(QPushButton):
                button.click()
        for name in transfers:
            getattr(actions, name).assert_called_with(include_settings=True)
    monkeypatch.setattr(QDialog, 'exec', inspect)
    settings._open_data_management()
    settings.deleteLater()


def test_dark_and_light_theme_switching(qapp):
    try:
        apply_theme(qapp, 'dark', font_size=11)
        assert current_theme_name() == 'dark'
        assert qapp.palette().window().color().name() == THEMES['dark']['CANVAS']
        assert 'font-size: 11pt;' in qapp.styleSheet()
    finally:
        apply_theme(qapp, 'light')
        assert current_theme_name() == 'light'
        assert qapp.palette().window().color().name() == THEMES['light']['CANVAS']


def test_add_group_dialog_defaults_to_top_level_and_supports_selecting_parent(qapp, tmp_path, monkeypatch):
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QDialogButtonBox

    monkeypatch.chdir(tmp_path)
    window = SubGroupWindow()
    assert not hasattr(window, 'add_subgroup_btn')

    def create_top():
        dlg = qapp.activeModalWidget()
        assert dlg.parent_combo.currentData() == ''
        dlg.setTextValue('物流')
        dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

    QTimer.singleShot(0, create_top)
    window.add_group_btn.click()
    assert window.group_order == ['售前', '售后', '物流']

    def create_sub():
        dlg = qapp.activeModalWidget()
        idx = dlg.parent_combo.findData('售前')
        assert idx > 0
        dlg.parent_combo.setCurrentIndex(idx)
        dlg.setTextValue('发货时效')
        dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

    QTimer.singleShot(0, create_sub)
    window.add_group_btn.click()
    assert window.group_order == ['售前', '售前/发货时效', '售后', '物流']

    def create_grandchild():
        dlg = qapp.activeModalWidget()
        assert dlg.parent_combo.currentData() == '售前/发货时效'
        dlg.setTextValue('节假日')
        dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

    QTimer.singleShot(0, create_grandchild)
    window.add_group(default_parent='售前/发货时效')
    assert window.get_current_group() == '售前/发货时效/节假日'
    assert window.group_list.currentItem().toolTip() == window.get_current_group()
    assert not window.group_up_btn.isEnabled() and not window.group_down_btn.isEnabled()

    def move_branch():
        dlg = qapp.activeModalWidget()
        assert dlg.parent_combo.findData('售前/发货时效/节假日') == -1
        dlg.parent_combo.setCurrentIndex(dlg.parent_combo.findData('物流'))
        dlg.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

    window.group_list.setCurrentRow(1)
    QTimer.singleShot(0, move_branch)
    window.reparent_group()
    assert window.get_current_group() == '物流/发货时效'
    assert window.group_order == ['售前', '售后', '物流', '物流/发货时效', '物流/发货时效/节假日']
    window.deleteLater()


def _contrast(first, second):
    def luminance(hex_color):
        rgb = (int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
        linear = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb)
        return 0.05 + sum(c * w for c, w in zip(linear, (0.2126, 0.7152, 0.0722)))

    a, b = luminance(first), luminance(second)
    return max(a, b) / min(a, b)


@pytest.mark.parametrize('name', THEMES)
def test_theme_text_focus_and_send_contrast(name):
    colors = THEMES[name]
    for fg, backgrounds in (
        ('INK', ['CANVAS', 'SURFACE', 'TINT', 'HOVER', 'SELECTED']),
        ('MUTED', ['CANVAS', 'SURFACE', 'HOVER', 'SELECTED']),
        ('ACCENT', ['TINT', 'SELECTED', 'SURFACE']),
        ('DISABLED', ['CANVAS']),
        ('SEND_FG', ['SEND_BG', 'SEND_HOVER']),
        ('HIGHLIGHT_FG', ['HIGHLIGHT_BG']),
    ):
        for bg in backgrounds:
            assert _contrast(colors[fg], colors[bg]) >= 4.5, (name, fg, bg)
    assert _contrast(colors['FOCUS'], colors['CANVAS']) >= 3
    assert colors['SEND_BG'] != colors['SEND_HOVER']
    assert len({colors[k] for k in ('SURFACE', 'HOVER', 'SELECTED')}) == 3


def test_all_badge_text_colors_remain_legible():
    from config import ENTRY_COLORS
    from widgets.theme import badge_text_color

    for color, _ in ENTRY_COLORS:
        if color:
            assert _contrast(badge_text_color(color), color) >= 4.5
