import json
import pytest

from PyQt6.QtCore import QEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow, QMenu, QSystemTrayIcon

from main_window import KefuHelperApp
from widgets import dock_tracker


class DockTestWindow(KefuHelperApp):
    def __init__(self):
        QMainWindow.__init__(self)
        self.data = {'演示': [{'html_content': '测试话术', 'tags': []}]}
        self.group_order = ['演示']
        self.settings = {}
        self.floating_search = None
        self._setup_tray()


def test_dock_ai_opens_existing_dialog_above_right_panel(qapp, monkeypatch):
    import win32con
    import win32gui
    from PyQt6.QtCore import Qt
    from widgets.search_widget import FloatingSearchWidget
    from widgets.stats_ai_dialogs import AIReplyDialog
    from widgets import stats_ai_dialogs

    if qapp.platformName() != 'windows':
        pytest.skip('需要 Windows 原生窗口层级')
    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    monkeypatch.setattr(FloatingSearchWidget, 'update_position', lambda self: None)
    monkeypatch.setattr(stats_ai_dialogs, '_external_window_title', lambda hwnd: '测试聊天' if hwnd == 10 else '')
    opened = []

    def open_dialog(dialog):
        dialog.show()
        assert dialog.isVisible()
        dock_hwnd = int(dock.winId())
        assert not win32gui.GetWindowLong(dock_hwnd, win32con.GWL_EXSTYLE) & win32con.WS_EX_TOPMOST
        z_order = []
        win32gui.EnumWindows(lambda hwnd, _: z_order.append(hwnd) or True, None)
        assert z_order.index(int(dialog.winId())) < z_order.index(dock_hwnd)
        opened.append((dialog.parentWidget(), dialog.target_hwnd, dialog.target_focus_hwnd))
        dialog.reject()

    monkeypatch.setattr(AIReplyDialog, 'exec', open_dialog)
    window = DockTestWindow()
    from config import SETTINGS_DOCK_WIDTH_MIN
    window.settings.update(dock_position='右侧', dock_width=SETTINGS_DOCK_WIDTH_MIN)
    window._ai_paste_target = None
    dock = window.floating_search = FloatingSearchWidget(window)
    dock.show()
    qapp.processEvents()
    assert not dock.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    dock.last_tracked_hwnd, dock.last_tracked_focus_hwnd = 10, 11
    layout = dock.right_header_widget.layout()
    assert layout.indexOf(dock.ai_btn) + 1 == layout.indexOf(dock.pin_btn)
    assert dock.ai_btn.isVisible() and not dock.ai_btn.icon().isNull()
    assert dock.ai_btn.geometry().right() < dock.pin_btn.geometry().left()
    assert dock.right_header_widget.rect().contains(dock.pin_btn.geometry())
    dock.ai_btn.click()
    assert opened == [(dock, 10, 11)] and not window.isVisible()
    assert not qapp.quitOnLastWindowClosed()
    assert dock.isVisible() and dock.position_timer.isActive()
    dock.set_orientation('底部')
    assert not dock.ai_btn.isVisible()
    dock.stop_dock()
    dock.deleteLater()
    window.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_tray_menu_toggles_main_window_and_restores_minimized(qapp, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    window = DockTestWindow()
    saved = []
    window._last_geometry_str = ''
    monkeypatch.setattr(window, '_save_document', lambda data, order, settings: saved.append(settings.copy()) or True)
    menu = window.tray_icon.contextMenu()
    action = menu.actions()[0]

    assert action.text() == '显示窗口'
    action.trigger()
    menu.aboutToShow.emit()
    assert window.isVisible() and action.text() == '隐藏窗口'

    action.trigger()
    menu.aboutToShow.emit()
    assert not window.isVisible() and action.text() == '显示窗口'
    assert saved == [dict(window_geometry=window._geometry_str())]

    window.showMinimized()
    menu.aboutToShow.emit()
    assert action.text() == '显示窗口'
    action.trigger()
    menu.aboutToShow.emit()
    assert window.isVisible() and not window.isMinimized() and action.text() == '隐藏窗口'

    window.close()
    menu.aboutToShow.emit()
    assert not window.isVisible() and action.text() == '显示窗口'
    window.on_tray_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
    menu.aboutToShow.emit()
    assert window.isVisible() and action.text() == '隐藏窗口'
    assert window.dock_toggle_action.text() == '启用吸附'
    window.hide()
    window.deleteLater()


def test_tray_exit_across_repeated_dock_sessions(qapp, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    window = DockTestWindow()
    action = window.dock_toggle_action
    assert action.isEnabled() and action.text() == '启用吸附'
    for index in range(100):
        orientation = '右侧' if index % 2 else '底部'
        window.settings['dock_position'] = orientation
        action.trigger()
        dock = window.floating_search
        assert dock.isVisible() and dock.position_timer.isActive() and action.text() == '退出吸附'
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
        assert not dock.isVisible() and action.text() == '启用吸附'
        assert not any(timer.isActive() for timer in
                       (dock.position_timer, dock.search_timer))
        assert not dock.findChildren(QMenu)
        assert dock.last_tracked_hwnd is None and not dock.search_edit.text()
    QTest.qWait(200)
    assert not dock.findChildren(QMenu)
    saved = json.loads((tmp_path / 'Date.json').read_text('utf-8'))
    assert saved['settings']['dock_enabled'] is False
    assert saved['data'] == window.data
    window.deleteLater()


def test_tray_enable_when_follow_disabled_and_save_fails(qapp, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    window = DockTestWindow()
    window.settings.update(dock_enabled=True, floating_search_enabled=False)
    window._apply_float_search()
    action = window.dock_toggle_action
    assert window.floating_search is None and action.text() == '启用吸附'
    with monkeypatch.context() as patch:
        patch.setattr(window, '_save_document', lambda *args: False)
        action.trigger()
    assert not window.settings['floating_search_enabled'] and action.text() == '启用吸附'
    action.trigger()
    assert window.floating_search.isVisible() and action.text() == '退出吸附'
    assert window.floating_search._orientation == '右侧'
    action.trigger()
    assert not window.settings['dock_enabled']
    window.deleteLater()


def test_resize_drag_persists_both_dimensions_and_rolls_back_on_failure(qapp, monkeypatch, tmp_path):
    from PyQt6.QtCore import QPoint, QPointF, QRect, Qt
    from PyQt6.QtGui import QMouseEvent
    from widgets.search_widget import FloatingSearchWidget

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    monkeypatch.setattr(FloatingSearchWidget, 'update_position', lambda self: None)
    window = DockTestWindow()
    window.settings['dock_position'] = '右侧'
    window.dock_toggle_action.trigger()
    dock = window.floating_search
    dock.move(dock.screen().availableGeometry().topLeft() + QPoint(30, 30))

    def drag_corner(dx, dy):
        local = QPoint(dock.width() - 2, dock.height() - 2)
        start = dock.mapToGlobal(local)
        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        modifiers = Qt.KeyboardModifier.NoModifier
        qapp.sendEvent(dock, QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(local), QPointF(start),
                                       left, left, modifiers))
        target = start + QPoint(dx, dy)
        qapp.sendEvent(dock, QMouseEvent(QEvent.Type.MouseMove, QPointF(local), QPointF(target),
                                       none, left, modifiers))
        qapp.sendEvent(dock, QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(local), QPointF(target),
                                       left, none, modifiers))

    drag_corner(70, -50)
    assert (dock.width(), dock.height()) == (330, 370)
    saved = json.loads((tmp_path / 'Date.json').read_text('utf-8'))['settings']
    assert (saved['dock_width'], saved['dock_height']) == (330, 370)

    edge = QPoint(dock.width() - 2, dock.height() // 2)
    no_button = Qt.MouseButton.NoButton
    qapp.sendEvent(dock, QMouseEvent(QEvent.Type.MouseMove, QPointF(edge), QPointF(dock.mapToGlobal(edge)),
                                   no_button, no_button, Qt.KeyboardModifier.NoModifier))
    assert dock.cursor().shape() == Qt.CursorShape.SizeHorCursor
    viewport = dock.result_list.viewport()
    row = dock.result_list.visualItemRect(dock.result_list.item(0)).center()
    qapp.sendEvent(viewport, QMouseEvent(QEvent.Type.MouseMove, QPointF(row), QPointF(viewport.mapToGlobal(row)),
                                       no_button, no_button, Qt.KeyboardModifier.NoModifier))
    assert viewport.cursor().shape() == Qt.CursorShape.ArrowCursor

    with monkeypatch.context() as patch:
        patch.setattr(window, '_save_document', lambda *args: False)
        drag_corner(20, -30)
    assert (dock.width(), dock.height()) == (330, 370)
    assert window.settings['dock_height'] == 370

    dock._apply_right_size(target_height=240, screen_area=QRect(0, 0, 300, 300))
    assert (dock.width(), dock.height()) == (300, 300)
    assert (window.settings['dock_width'], window.settings['dock_height']) == (330, 370)
    window.dock_toggle_action.trigger()
    window.dock_toggle_action.trigger()
    assert (dock.width(), dock.height()) == (330, 370)
    dock.stop_dock()
    dock.deleteLater()
    window.deleteLater()


def test_right_dock_draws_entry_mark_color_around_tag_text(qapp, monkeypatch):
    from PyQt6.QtCore import QPoint, Qt
    from widgets.entry_delegate import EntryDelegate
    from widgets.search_widget import FloatingSearchWidget

    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    monkeypatch.setattr(FloatingSearchWidget, 'update_position', lambda self: None)
    window = DockTestWindow()
    window.settings['dock_position'] = '右侧'
    window.data['演示'][0].update(tags=['库存', '售前'], color='#2e7d32')
    dock = FloatingSearchWidget(window)
    dock.show()
    item = dock.result_list.item(0)
    assert tuple(item.data(EntryDelegate.MARK_LABEL)) == ('库存', ' +1')
    assert item.data(EntryDelegate.BODY_PREVIEW)
    assert item.data(EntryDelegate.DETAILS) == '演示'
    assert '库存、售前' in item.toolTip()
    view = dock.result_list
    qapp.processEvents()
    image = view.viewport().grab().toImage()
    image.setDevicePixelRatio(1)
    image = image.scaled(view.viewport().size())
    rect = view.visualItemRect(item)
    mid = rect.center().y()
    assert image.pixelColor(3, mid).name() != '#2e7d32'
    assert any(image.pixelColor(x, y).name() == '#2e7d32' for x in range(25, min(110, rect.right()))
               for y in range(rect.top(), mid))
    sent = []
    monkeypatch.setattr(window, '_do_paste_text', lambda *args, **kwargs: sent.append(args))
    dock.last_tracked_hwnd = 123
    prefix = max(view.fontMetrics().horizontalAdvance(f'{n}. ') for n in range(1, 10))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton,
                     pos=QPoint(rect.left() + 14 + prefix, rect.top() + 8))
    assert dock.search_edit.text() == '库存' and not sent
    window.data['演示'][0].update(title='标题', html_content='开头' * 30 + '命中')
    dock.pending_search_text = '命中'
    dock._refresh_result_list()
    hit = view.item(0)
    assert '命中' in hit.data(EntryDelegate.DETAILS)
    assert tuple(hit.data(EntryDelegate.MARK_LABEL)) == ('库存', ' +1')
    assert '库存、售前' in hit.toolTip()
    dock.pending_search_text = '售前'
    dock._refresh_result_list()
    assert tuple(view.item(0).data(EntryDelegate.MARK_LABEL)) == ('售前', ' +1')
    dock.stop_dock()
    dock.deleteLater()
    window.deleteLater()


def test_right_dock_restores_group_filter_from_disk_and_handles_removed_group(qapp, monkeypatch, tmp_path):
    from services.data_store import load_json_document
    from widgets.search_widget import FloatingSearchWidget

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    monkeypatch.setattr(FloatingSearchWidget, 'update_position', lambda self: None)
    window = DockTestWindow()
    window.settings['dock_position'] = '右侧'
    window.group_order.append('售后/物流')
    window.data['售后/物流'] = [{'html_content': '查物流'}]
    dock = FloatingSearchWidget(window)
    dock.show()
    dock.group_combo.setCurrentIndex(dock.group_combo.findData('售后/物流'))
    assert dock.result_list.count() == 1
    dock.stop_dock()
    dock.deleteLater()
    window.settings = load_json_document('Date.json')['settings']
    assert window.settings['dock_group_filter'] == '售后/物流'

    reopened = FloatingSearchWidget(window)
    reopened.show()
    assert reopened.group_combo.currentData() == '售后/物流'
    assert reopened.result_list.item(0).text() == '查物流'
    del window.data['售后/物流']
    reopened.refresh_groups()
    assert reopened.group_combo.currentData() == ''
    reopened.stop_dock()
    reopened.deleteLater()
    window.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_right_dock_row_fills_input_and_hover_button_sends_exact_row(qapp, monkeypatch):
    from PyQt6.QtCore import QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    from widgets.search_widget import FloatingSearchWidget

    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    monkeypatch.setattr(FloatingSearchWidget, 'update_position', lambda self: None)
    window = DockTestWindow()
    window.settings.update(dock_position='右侧', send_mode='paste_and_enter', dock_width=210, dock_height=270)
    window.data['演示'].append({'html_content': '第二条话术', 'tags': ['长标签' * 30]})
    window.data['演示'].extend({'html_content': '长正文' * 50} for _ in range(24))
    calls = []
    usage = []
    def submit(html, usage_entry, **kwargs):
        calls.append((html, kwargs))
        usage.append(usage_entry)

    monkeypatch.setattr(window, '_do_paste_text', submit)
    monkeypatch.setattr(window, 'record_entry_usage', lambda group, idx: usage.append((group, idx)))
    dock = FloatingSearchWidget(window)
    dock.show()
    dock.last_tracked_hwnd, dock.last_tracked_focus_hwnd = 100, 200
    view = dock.result_list
    button = dock.direct_send_button
    viewport = view.viewport()
    qapp.processEvents()
    assert view.verticalScrollBar().isVisible()
    assert not view.horizontalScrollBar().isVisible()
    assert view.horizontalScrollBar().maximum() == 0

    def hover(row):
        pos = row.center()
        event = QMouseEvent(QEvent.Type.MouseMove, QPointF(pos), QPointF(viewport.mapToGlobal(pos)),
                            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        qapp.sendEvent(viewport, event)

    view.setCurrentRow(0)
    second_row = view.visualItemRect(view.item(1))
    hover(second_row)
    assert button.isVisible() and second_row.contains(button.geometry())
    assert second_row.width() == viewport.width()
    assert button.geometry().right() == viewport.rect().right() - 4
    assert view.currentRow() == 0
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert calls == [('第二条话术', {'target_hwnd': 100, 'target_focus_hwnd': 200, 'auto_enter': True})]
    assert usage == [window.data['演示'][1]]

    first_row = view.visualItemRect(view.item(0))
    hover(first_row)
    QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=first_row.center())
    assert calls[-1] == ('测试话术', {'target_hwnd': 100, 'target_focus_hwnd': 200, 'auto_enter': False})
    assert usage[-1] is window.data['演示'][0] and len(usage) == 2
    QTest.keyClick(view, Qt.Key.Key_Return)
    QTest.keyClick(view, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(view, Qt.Key.Key_2)
    assert [(html, opts['auto_enter']) for html, opts in calls[2:]] == [
        ('测试话术', False), ('测试话术', True), ('第二条话术', False),
    ]

    window.settings['dock_width'] = 150
    dock.set_orientation('右侧')
    qapp.processEvents()
    view.scrollToBottom()
    last_row = view.visualItemRect(view.item(view.count() - 1))
    assert view.horizontalScrollBar().maximum() == 0 and last_row.width() == viewport.width()
    hover(last_row)
    assert button.isVisible() and button.geometry().right() == viewport.rect().right() - 4
    view.scrollToTop()
    assert button.isHidden()
    second_row = view.visualItemRect(view.item(1))
    first_row = view.visualItemRect(view.item(0))
    hover(second_row)
    assert button.isVisible()
    qapp.sendEvent(viewport, QEvent(QEvent.Type.Leave))
    assert button.isHidden()
    hover(first_row)
    assert button.isVisible()
    dock.pending_search_text = '无匹配'
    dock._refresh_result_list()
    assert button.isHidden() and not dock.result_hint.isVisible()
    dock.stop_dock()
    dock.deleteLater()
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
                          IsIconic=lambda hwnd: False, IsWindowVisible=lambda hwnd: True)
    monkeypatch.setattr(dock_tracker, 'win32gui', api)
    monkeypatch.setattr(dock_tracker, 'is_shell_surface_window', lambda *args: False)
    monkeypatch.setattr(dock_tracker.win32process, 'GetWindowThreadProcessId', lambda hwnd: (1, os.getpid()))
    widget.update_position()
    assert (widget.last_tracked_hwnd, widget.last_tracked_focus_hwnd) == (99, 100)


def test_dock_raises_once_when_chat_returns_to_foreground(qapp, monkeypatch):
    import os
    from types import SimpleNamespace
    import widgets.search_widget as search

    foreground = 0
    modal = None
    monkeypatch.setattr(dock_tracker, 'win32gui', SimpleNamespace(
        GetForegroundWindow=lambda: foreground,
        IsWindow=lambda hwnd: bool(hwnd), IsWindowVisible=lambda hwnd: True, IsIconic=lambda hwnd: False,
    ))
    monkeypatch.setattr(dock_tracker, 'is_shell_surface_window', lambda *_: False)
    monkeypatch.setattr(dock_tracker.win32process, 'GetWindowThreadProcessId',
                        lambda hwnd: (1, os.getpid() if hwnd == 5 else os.getpid() + 1))
    monkeypatch.setattr(dock_tracker, 'get_focused_window', lambda hwnd, *_: hwnd + 1)
    monkeypatch.setattr(dock_tracker, 'QApplication', SimpleNamespace(activeModalWidget=lambda: modal))
    raised = []
    monkeypatch.setattr(search.FloatingSearchWidget, 'raise_', lambda self: raised.append(foreground))

    dock = search.FloatingSearchWidget()
    dock.show()
    dock.pin_btn.setChecked(True)
    foreground = 99
    dock.update_position()
    dock.update_position()
    assert raised == [99]

    modal = dock
    dock.update_position()
    assert raised == [99]
    modal = None
    foreground = 5
    dock.update_position()
    assert raised == [99] and dock.last_tracked_focus_hwnd == 100
    foreground = 99
    dock.update_position()
    dock.update_position()
    assert raised == [99, 99]
    dock.stop_dock()
    dock.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize('invalid_state', ['closed', 'hidden', 'minimized'])
def test_lost_target_hides_dock_until_an_eligible_window_returns(qapp, monkeypatch, invalid_state):
    from types import SimpleNamespace
    import widgets.search_widget as search

    window = DockTestWindow()
    window.settings.update(dock_position='右侧', dock_filter_mode='custom',
                           dock_target_processes=['weixin.exe'])
    foreground = None
    valid = True
    monkeypatch.setattr(dock_tracker, 'win32gui', SimpleNamespace(
        GetForegroundWindow=lambda: foreground,
        IsWindow=lambda hwnd: hwnd != 99 or valid or invalid_state != 'closed',
        IsWindowVisible=lambda hwnd: hwnd != 99 or valid or invalid_state != 'hidden',
        IsIconic=lambda hwnd: hwnd == 99 and not valid and invalid_state == 'minimized',
    ))
    monkeypatch.setattr(dock_tracker, 'is_shell_surface_window', lambda hwnd, api: hwnd == 10)
    monkeypatch.setattr(dock_tracker.win32process, 'GetWindowThreadProcessId', lambda hwnd: (1, 999999))
    monkeypatch.setattr(dock_tracker, 'get_window_process_name',
                        lambda hwnd: 'weixin.exe' if hwnd == 101 else 'notepad.exe')
    monkeypatch.setattr(dock_tracker, 'get_focused_window', lambda hwnd, *args: hwnd + 1)

    dock = search.FloatingSearchWidget(window)
    dock.show()
    dock.last_tracked_hwnd, dock.last_tracked_focus_hwnd = 99, 100
    foreground = 10
    dock.update_position()
    assert dock.isVisible() and dock.last_tracked_hwnd == 99

    valid = False
    dock.update_position()
    assert not dock.isVisible() and dock.position_timer.isActive()
    assert (dock.last_tracked_hwnd, dock.last_tracked_focus_hwnd) == (None, None)

    foreground = 77
    dock.update_position()
    assert not dock.isVisible() and dock.last_tracked_hwnd is None
    dock.pin_btn.setChecked(True)
    foreground = 101
    dock.update_position()
    assert dock.isVisible() and dock.position_timer.isActive()
    assert (dock.last_tracked_hwnd, dock.last_tracked_focus_hwnd) == (101, 102)
    dock.stop_dock()
    dock.deleteLater()
    window.deleteLater()


def test_pin_keeps_dock_visible_and_unlocked_handle_can_move_it(qapp, monkeypatch):
    import os
    from types import SimpleNamespace
    from PyQt6.QtCore import QPoint, QPointF, Qt
    from PyQt6.QtGui import QMouseEvent
    import widgets.search_widget as search

    foreground = 0
    minimized = False
    monkeypatch.setattr(dock_tracker, 'win32gui', SimpleNamespace(
        GetForegroundWindow=lambda: foreground,
        IsWindow=lambda hwnd: bool(hwnd), IsWindowVisible=lambda hwnd: True,
        IsIconic=lambda hwnd: hwnd == 99 and minimized,
    ))
    monkeypatch.setattr(dock_tracker, 'is_shell_surface_window', lambda *_: False)
    monkeypatch.setattr(dock_tracker.win32process, 'GetWindowThreadProcessId', lambda _: (1, os.getpid() + 1))
    monkeypatch.setattr(dock_tracker, 'get_focused_window', lambda hwnd, *_: hwnd + 1)
    dock = search.FloatingSearchWidget()
    dock.show()
    original = dock.screen().availableGeometry().topLeft() + QPoint(10, 10)
    dock.move(original)
    unlocked = dock.pin_btn.icon().cacheKey()
    dock.pin_btn.click()
    locked = dock.pin_btn.icon().cacheKey()
    assert unlocked != locked and '已固定' in dock.pin_btn.toolTip()

    foreground = 99
    dock.update_position()
    assert dock.last_tracked_focus_hwnd == 100
    minimized = True
    dock.update_position()
    assert dock.isVisible() and dock.pos() == original
    assert dock.pin_btn.isChecked() and dock.pin_btn.icon().cacheKey() == locked
    assert (dock.last_tracked_hwnd, dock.last_tracked_focus_hwnd) == (None, None)

    def drag():
        grip = dock.move_handle
        start = grip.mapToGlobal(grip.rect().center())
        end = start + QPoint(40, 30)
        left = Qt.MouseButton.LeftButton
        no_button = Qt.MouseButton.NoButton
        for kind, position, button, buttons in (
            (QEvent.Type.MouseButtonPress, start, left, left),
            (QEvent.Type.MouseMove, end, no_button, left),
            (QEvent.Type.MouseButtonRelease, end, left, no_button),
        ):
            event = QMouseEvent(kind, QPointF(grip.mapFromGlobal(position)), QPointF(position),
                                button, buttons, Qt.KeyboardModifier.NoModifier)
            qapp.sendEvent(grip, event)

    drag()
    assert dock.pos() == original
    dock.pin_btn.click()
    assert dock.pin_btn.icon().cacheKey() == unlocked
    drag()
    assert dock.pos() == original + QPoint(40, 30)
    dock.pin_btn.click()
    minimized = False
    dock.update_position()
    assert dock.pos() == original + QPoint(40, 30) and dock.last_tracked_focus_hwnd == 100
    dock.stop_dock()
    dock.deleteLater()
    qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize('pinned', [False, True])
def test_native_minimize_clears_target_and_keeps_only_pinned_dock(qapp, monkeypatch, pinned):
    from PyQt6.QtWidgets import QWidget
    import widgets.search_widget as search

    if qapp.platformName() != 'windows':
        pytest.skip('需要 Windows 原生窗口')
    monkeypatch.setattr(dock_tracker.win32gui, 'GetForegroundWindow', lambda: 0)
    target = QWidget()
    target.show()
    dock = search.FloatingSearchWidget()
    dock.show()
    assert dock._orientation == '右侧'
    dock.pin_btn.setChecked(pinned)
    hwnd = int(target.winId())
    dock.last_tracked_hwnd = hwnd
    qapp.processEvents()
    assert dock_tracker.is_visible_window(hwnd, dock_tracker.win32gui) and dock.isVisible()

    target.showMinimized()
    qapp.processEvents()
    dock.update_position()
    assert dock_tracker.win32gui.IsIconic(hwnd)
    assert dock.isVisible() == pinned and dock.last_tracked_hwnd is None
    assert dock.pin_btn.isChecked() == pinned
    assert dock.position_timer.isActive()
    dock.stop_dock()
    target.close()
    dock.deleteLater()
    target.deleteLater()


def test_process_filter_cache_checks_identity_settings_and_expiry(qapp, monkeypatch):
    from types import SimpleNamespace
    from widgets.search_widget import FloatingSearchWidget

    dock = FloatingSearchWidget()
    dock.parent_app = SimpleNamespace(settings={
        'dock_filter_mode': 'custom', 'dock_target_processes': ['chat.exe'],
    })
    clock = [0]
    calls = []
    monkeypatch.setattr(dock_tracker, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(dock_tracker, 'get_window_process_name',
                        lambda hwnd: calls.append(hwnd) or 'chat.exe')
    assert dock._matches_target(1, 2) and dock._matches_target(1, 2)
    assert calls == [1]
    assert dock._matches_target(1, 3)
    assert dock._matches_target(2, 3)
    dock.parent_app.settings['dock_target_processes'].clear()
    assert not dock._matches_target(2, 3)
    assert calls == [1, 1, 2, 2]
    clock[0] = 1.0
    assert not dock._matches_target(2, 3)
    assert calls == [1, 1, 2, 2, 2]
    dock.stop_dock()
    assert dock._filter_cache is None
    dock.deleteLater()


def test_dock_standby_resumes_and_refreshes_focus(qapp, monkeypatch):
    from types import SimpleNamespace
    from widgets.search_widget import FloatingSearchWidget

    monkeypatch.setattr(dock_tracker, 'win32gui', SimpleNamespace(
        GetForegroundWindow=lambda: 42, IsWindow=lambda _: True, IsIconic=lambda _: False,
        IsWindowVisible=lambda _: True))
    monkeypatch.setattr(dock_tracker, 'win32process', SimpleNamespace(
        GetWindowThreadProcessId=lambda _: (1, 999999)))
    monkeypatch.setattr(dock_tracker, 'is_shell_surface_window', lambda *_: False)
    focused = iter([52, 53, 54])
    monkeypatch.setattr(dock_tracker, 'get_focused_window', lambda *_: next(focused))
    monkeypatch.setattr(dock_tracker, 'window_frame', lambda _: None)
    dock = FloatingSearchWidget()
    dock.show()
    assert dock.last_tracked_focus_hwnd == 52
    dock._hide_until_target()
    assert dock.position_timer.interval() == dock.STANDBY_MS
    dock.update_position()
    assert dock.isVisible() and dock.position_timer.interval() == dock.TRACK_MS
    assert dock.last_tracked_focus_hwnd == 53
    dock.update_position()
    assert dock.last_tracked_focus_hwnd == 54
    dock.stop_dock()
    dock.deleteLater()


def test_negative_origin_scaled_secondary_display():
    from types import SimpleNamespace
    from PyQt6.QtCore import QPoint, QRect
    from widgets.dock_geometry import logical_rect, resized_rect

    frame = SimpleNamespace(left=-2250, top=150, right=-1050, bottom=1050)
    rect = logical_rect(frame, (-2400, 0), QPoint(-1600, 0), 1.5)
    assert rect == QRect(-1500, 100, 800, 600)
    with pytest.raises(ValueError):
        logical_rect(frame, (0, 0), QPoint(), 0)
    original = QRect(-1500, 100, 200, 500)
    area = QRect(-1600, 0, 1600, 800)
    expanded = resized_rect(original, area, -1, True, QPoint(-1000, 1000))
    assert expanded == QRect(-1600, 100, 300, 700)
    assert expanded.right() == original.right()
