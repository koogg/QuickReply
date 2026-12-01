import json

from PyQt6.QtCore import QEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu, QSystemTrayIcon

from main_window import KefuHelperApp


class DockTestWindow(KefuHelperApp):
    def __init__(self):
        QMainWindow.__init__(self)
        self.data = {'演示': [{'html_content': '测试话术', 'tags': []}]}
        self.group_order = ['演示']
        self.settings = {}
        self.floating_search = None
        self._setup_tray()


def test_tray_exit_across_repeated_dock_sessions(qapp, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    window = DockTestWindow()
    action = next(a for a in window.tray_icon.contextMenu().actions() if a.text() == '退出吸附')
    assert not action.isEnabled()
    for index in range(100):
        orientation = '右侧' if index % 2 else '底部'
        window.settings['dock_position'] = orientation
        window._toggle_dock_hotkey()
        dock = window.floating_search
        assert dock.isVisible() and dock.position_timer.isActive() and action.isEnabled()
        dock.search_edit.setText('测试')
        assert dock.search_timer.isActive()
        if orientation == '右侧':
            assert dock.result_list.count() == 1
        elif index % 4 == 0:
            dock._do_search()
            assert dock.results_menu.isVisible()
        dock.last_tracked_hwnd = 123
        action.trigger()
        qapp.processEvents()
        qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not dock.isVisible() and not action.isEnabled()
        assert not any(timer.isActive() for timer in
                       (dock.position_timer, dock.search_timer, dock._dock_save_timer))
        assert not dock.findChildren(QMenu)
        assert dock.last_tracked_hwnd is None and not dock.search_edit.text()
    QTest.qWait(200)
    assert not dock.findChildren(QMenu)
    saved = json.loads((tmp_path / 'Date.json').read_text('utf-8'))
    assert saved['settings']['dock_enabled'] is False
    assert saved['data'] == window.data
    window.deleteLater()


def test_tray_exit_when_follow_disabled_and_save_fails(qapp, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    window = DockTestWindow()
    window.settings.update(dock_enabled=True, floating_search_enabled=False)
    window._apply_float_search()
    assert window.floating_search is None and window.exit_dock_action.isEnabled()
    with monkeypatch.context() as patch:
        patch.setattr(window, '_save_document', lambda *args: False)
        window.exit_dock_action.trigger()
    assert window.settings['dock_enabled'] and window.exit_dock_action.isEnabled()
    window.exit_dock_action.trigger()
    assert not window.settings['dock_enabled']
    window.deleteLater()


def test_keyboard_interrupt_requests_clean_exit(qapp, monkeypatch):
    import sys
    previous_hook = sys.excepthook
    try:
        from main import show_error_and_exit
    finally:
        sys.excepthook = previous_hook
    exit_codes = []
    monkeypatch.setattr(QApplication, 'exit', staticmethod(exit_codes.append))
    show_error_and_exit(KeyboardInterrupt, KeyboardInterrupt(), None)
    assert exit_codes == [130]


def test_own_window_does_not_replace_external_target(qapp, monkeypatch):
    import os
    from types import SimpleNamespace
    import widgets.search_widget as search

    widget = search.FloatingSearchWidget()
    widget.last_tracked_hwnd = 99
    widget.last_tracked_focus_hwnd = 100
    api = SimpleNamespace(GetForegroundWindow=lambda: 5, IsWindow=lambda hwnd: True,
                          IsIconic=lambda hwnd: False)
    monkeypatch.setattr(search, 'win32gui', api)
    monkeypatch.setattr(search, 'is_shell_surface_window', lambda *args: False)
    monkeypatch.setattr(search.win32process, 'GetWindowThreadProcessId', lambda hwnd: (1, os.getpid()))
    widget.update_position()
    assert (widget.last_tracked_hwnd, widget.last_tracked_focus_hwnd) == (99, 100)
