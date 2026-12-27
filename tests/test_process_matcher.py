from types import SimpleNamespace

from PyQt6.QtWidgets import QMainWindow

import widgets.search_widget as search
from main_window import KefuHelperApp
from widgets import dock_tracker
from services.data_store import build_document, load_json_document, migrate_document
from services.process_matcher import matches_process_filter, normalize_process_list


class DockFilterTestWindow(KefuHelperApp):
    def __init__(self):
        QMainWindow.__init__(self)
        self.group_order = ['售前', '售后']
        self.data = {
            '售前': [
                {'title': '欢迎语', 'html_content': '<p>你好</p>', 'tags': [], 'pinned': True, 'use_count': 2},
                {'title': '报价', 'html_content': '<p>价格表</p>', 'tags': []},
            ],
            '售后': [
                {'title': '退货', 'html_content': '<p>退货地址</p>', 'tags': []},
            ],
        }
        self.settings = {'dock_position': '右侧'}


def test_normalize_and_match_process_filter():
    assert normalize_process_list(' WeChat.exe ; chrome.exe\nwechat.exe ') == [
        'wechat.exe', 'chrome.exe'
    ]
    assert matches_process_filter('notepad.exe', 'all', ['WeChat.exe']) is True
    assert matches_process_filter('WeChat.exe', 'custom', ['wechat.exe']) is True
    assert matches_process_filter('WeChat.exe', 'custom', ['wechat']) is True
    assert matches_process_filter('notepad.exe', 'custom', ['wechat.exe']) is False
    assert matches_process_filter('notepad.exe', 'custom', []) is False
    assert not matches_process_filter('', 'custom', ['wechat.exe'])


def test_dock_filter_migration_retains_allowed_apps_only():
    for old_mode, mode, targets in (
        ('whitelist', 'custom', ['wechat.exe']),
        ('blacklist', 'all', []),
        ('all', 'all', ['wechat.exe']),
    ):
        document = build_document({}, [], {'dock_filter_mode': old_mode, 'dock_target_processes': ['WeChat.EXE']})
        settings = migrate_document(document)['settings']
        assert settings == {'dock_filter_mode': mode, 'dock_target_processes': targets}


def test_right_dock_group_browser_and_pin_state(qapp, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    window = DockFilterTestWindow()
    dock = search.FloatingSearchWidget(window)
    dock.set_orientation('右侧')

    assert dock.group_combo.count() == 4
    idx = dock.group_combo.findData('售前')
    dock.group_combo.setCurrentIndex(idx)
    qapp.processEvents()
    assert dock.result_list.count() == 2

    fav_idx = dock.group_combo.findData('__favorites__')
    dock.group_combo.setCurrentIndex(fav_idx)
    qapp.processEvents()
    assert dock.result_list.count() == 1
    assert '欢迎语' in dock.result_list.item(0).text()

    # 自定义列表未命中时进入待机隐藏，保持 position_timer 存活
    window.settings['dock_filter_mode'] = 'custom'
    window.settings['dock_target_processes'] = ['wechat.exe']
    dock.show()
    api = SimpleNamespace(
        GetForegroundWindow=lambda: 123,
        IsWindow=lambda h: True,
        IsIconic=lambda h: False,
        IsWindowVisible=lambda h: True,
    )
    monkeypatch.setattr(dock_tracker, 'win32gui', api)
    monkeypatch.setattr(dock_tracker, 'is_shell_surface_window', lambda *args: False)
    monkeypatch.setattr(dock_tracker.win32process, 'GetWindowThreadProcessId', lambda h: (1, 999999))
    monkeypatch.setattr(dock_tracker, 'get_window_process_name', lambda h: 'notepad.exe')

    dock.update_position()
    assert dock._standby_hidden is True
    assert not dock.isVisible()
    assert dock.position_timer.isActive()

    dock.stop_dock()
    assert not dock.position_timer.isActive()
    dock.deleteLater()
    window.deleteLater()


def test_default_dock_apps_and_existing_lists(qapp):
    from PyQt6.QtWidgets import QPushButton
    from widgets.settings_dialog import SettingsDialog

    dialog = SettingsDialog({})
    assert all(button.text() != '常用预设' for button in dialog.findChildren(QPushButton))
    targets = dialog.get_settings()['dock_target_processes']
    assert len(targets) == len(set(targets))
    assert not {'chrome.exe', 'msedge.exe'}.intersection(targets)
    for exe in ('WeChat.exe', 'Weixin.exe', 'PddWorkbench.exe', 'JMWorkStation.exe',
                '千帆客服工作台.exe', '飞鸽客服工作台.exe', '抖店工作台.exe'):
        assert matches_process_filter(exe, 'custom', targets)
    dialog.deleteLater()
    for saved in ([], ['customchat.exe', 'chrome.exe', 'msedge.exe']):
        stored = {'dock_filter_mode': 'custom', 'dock_target_processes': saved}
        settings = migrate_document(build_document({}, [], stored))['settings']
        dialog = SettingsDialog(settings)
        assert dialog.get_settings()['dock_target_processes'] == saved
        dialog.deleteLater()


def test_dock_adds_app_to_disk_and_settings_can_remove_it(qapp, monkeypatch, tmp_path):
    from PyQt6.QtWidgets import QPushButton
    from widgets.settings_dialog import SettingsDialog

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(search, 'get_window_process_name', lambda hwnd: 'wechat.exe' if hwnd == 20 else '')
    monkeypatch.setattr(search.QMessageBox, 'information', lambda *_: None)
    window = DockFilterTestWindow()
    window.settings.update(dock_filter_mode='all', dock_target_processes=[])
    dock = search.FloatingSearchWidget(window)
    dock.last_tracked_hwnd = 20
    selections = []

    def choose(parent, targets, preferred):
        assert parent is dock
        selections.append((targets, preferred))
        return 'wechat.exe'

    monkeypatch.setattr(search, 'choose_open_app', choose)
    header = dock.right_header_widget.layout()
    assert header.indexOf(dock.add_app_btn) + 1 == header.indexOf(dock.ai_btn)
    dock.add_app_btn.click()
    dock.add_app_btn.click()
    assert selections == [([], 'wechat.exe'), (['wechat.exe'], 'wechat.exe')]
    saved = load_json_document('Date.json')['settings']
    assert saved['dock_filter_mode'] == 'all' and saved['dock_target_processes'] == ['wechat.exe']

    dialog = SettingsDialog(saved)
    dialog.dock_process_list.setCurrentRow(0)
    remove = next(button for button in dialog.findChildren(QPushButton) if button.text() == '移除所选')
    remove.click()
    assert dialog.get_settings()['dock_target_processes'] == [] and not remove.isEnabled()
    dialog.deleteLater()
    dock.deleteLater()
    window.deleteLater()


def test_open_app_picker_prefers_current_app_and_skips_existing_targets(qapp, monkeypatch):
    from widgets import dock_apps

    monkeypatch.setattr(dock_apps, 'list_open_apps', lambda *_: {
        'notepad.exe': '便笺', 'wechat.exe': '微信', 'chrome.exe': '浏览器',
    })

    def choose(_parent, _title, _prompt, labels, current, editable):
        assert labels == ['微信（wechat.exe）', '便笺（notepad.exe）']
        assert current == 0 and not editable
        return labels[current], True

    monkeypatch.setattr(dock_apps.QInputDialog, 'getItem', choose)
    assert dock_apps.choose_open_app(None, ['chrome'], 'wechat.exe') == 'wechat.exe'
