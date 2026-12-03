from types import SimpleNamespace

from PyQt6.QtWidgets import QMainWindow

import widgets.search_widget as search
from main_window import KefuHelperApp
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
    assert matches_process_filter('WeChat.exe', 'whitelist', ['wechat.exe']) is True
    assert matches_process_filter('WeChat.exe', 'whitelist', ['wechat']) is True
    assert matches_process_filter('notepad.exe', 'whitelist', ['wechat.exe']) is False
    assert matches_process_filter('notepad.exe', 'whitelist', []) is False
    assert matches_process_filter('notepad.exe', 'blacklist', ['notepad.exe']) is False
    assert matches_process_filter('WeChat.exe', 'blacklist', ['notepad.exe']) is True


def test_right_dock_group_browser_and_pin_state(qapp, monkeypatch):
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

    # 白名单未命中时进入待机隐藏，保持 position_timer 存活
    window.settings['dock_filter_mode'] = 'whitelist'
    window.settings['dock_target_processes'] = ['wechat.exe']
    dock.show()
    api = SimpleNamespace(
        GetForegroundWindow=lambda: 123,
        IsWindow=lambda h: True,
        IsIconic=lambda h: False,
        IsWindowVisible=lambda h: True,
    )
    monkeypatch.setattr(search, 'win32gui', api)
    monkeypatch.setattr(search, 'is_shell_surface_window', lambda *args: False)
    monkeypatch.setattr(search.win32process, 'GetWindowThreadProcessId', lambda h: (1, 999999))
    monkeypatch.setattr(search, 'get_window_process_name', lambda h: 'notepad.exe')

    dock.update_position()
    assert dock._standby_hidden is True
    assert not dock.isVisible()
    assert dock.position_timer.isActive()

    dock.stop_dock()
    assert not dock.position_timer.isActive()
    dock.deleteLater()
    window.deleteLater()


def test_dock_presets_cover_support_clients_and_merge_without_duplicates(qapp):
    from widgets.settings_dialog import SettingsDialog

    dialog = SettingsDialog({'dock_target_processes': ['CustomChat.exe', 'WEIXIN.EXE']})
    dialog._fill_preset_processes()
    dialog._fill_preset_processes()
    targets = dialog.get_settings()['dock_target_processes']
    assert targets[:2] == ['customchat.exe', 'weixin.exe']
    assert len(targets) == len(set(targets))
    for exe in ('WeChat.exe', 'Weixin.exe', 'PddWorkbench.exe', 'JMWorkStation.exe',
                '千帆客服工作台.exe', '飞鸽客服工作台.exe', '抖店工作台.exe'):
        assert matches_process_filter(exe, 'whitelist', targets)
    dialog.deleteLater()
