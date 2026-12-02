import pytest
from PyQt6.QtWidgets import QMainWindow

from main_window import KefuHelperApp
from services.group_tree import (
    delete_group_tree,
    format_group_display,
    insert_subgroup_order,
    move_group_block,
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
    window.deleteLater()
