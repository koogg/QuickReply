from PyQt6.QtWidgets import QMainWindow, QMessageBox, QSystemTrayIcon

from config import APP_AUTHOR, APP_NAME, APP_VERSION
from main_window import KefuHelperApp


class LayoutOnlyWindow(KefuHelperApp):
    def __init__(self):
        QMainWindow.__init__(self)
        self.init_ui()


def test_application_version_in_title_and_tray(qapp, monkeypatch):
    about_messages = []
    monkeypatch.setattr(QSystemTrayIcon, 'show', lambda self: None)
    monkeypatch.setattr(
        QMessageBox, 'about', lambda parent, title, text: about_messages.append(text),
    )
    window = LayoutOnlyWindow()
    window._setup_tray()
    expected_title = f'{APP_NAME} v{APP_VERSION}'

    assert window.windowTitle() == expected_title
    assert window.title_bar.title_label.text() == expected_title
    assert window.tray_icon.toolTip() == expected_title
    about_action = next(
        action for action in window.tray_icon.contextMenu().actions()
        if action.text() == f'关于{APP_NAME}'
    )
    about_action.trigger()
    assert about_messages == [f'{expected_title}\n\n作者 {APP_AUTHOR}']


def test_main_splitter_respects_button_row_minimum_widths(qapp):
    window = LayoutOnlyWindow()
    window.show()
    qapp.processEvents()

    splitter = window.main_splitter
    assert splitter.childrenCollapsible() is False
    assert window.left_panel.minimumWidth() > 0
    assert window.right_panel.minimumWidth() > 0

    splitter.setSizes([0, 10_000])
    qapp.processEvents()
    assert splitter.sizes()[0] >= window.left_panel.minimumWidth()

    splitter.setSizes([10_000, 0])
    qapp.processEvents()
    assert splitter.sizes()[1] >= window.right_panel.minimumWidth()

    window.hide()
    window.deleteLater()
    qapp.processEvents()


def test_main_entry_list_keeps_group_and_cross_group_search_behavior(qapp):
    window = LayoutOnlyWindow()
    window.group_order = ['售前', '售后']
    window.data = {
        '售前': [{'html_content': '<p>产品价格</p>', 'tags': ['报价']}],
        '售后': [{'html_content': '<p>退款进度</p>', 'tags': ['退款']}],
    }
    window.refresh_group_list()
    window.group_list.setCurrentRow(0)

    assert window.scope_label.text() == '售前 · 1 条'
    assert window.entry_list.count() == 1
    assert window.entry_list.item(0).text() == '产品价格  #报价'

    window.refresh_entry_list('退款')
    assert window.entry_list.count() == 1
    assert window.scope_label.text() == '全部分组 · 找到 1 条'
    result = window.entry_list.item(0)
    assert result.data(window.ENTRY_GROUP_ROLE) == '售后'
    assert result.text() == '[售后] 退款进度  #退款'

    window.deleteLater()
    qapp.processEvents()


def test_clicking_marked_label_searches_from_main_and_quick_select(qapp):
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from widgets.quick_select import QuickSelectPopup

    window = LayoutOnlyWindow()
    window.settings = {}
    window.group_order = ['演示']
    title = '很长的标题' * 30
    window.data = {'演示': [{'title': title, 'html_content': '正文', 'color': '#2e7d32'},
                         {'title': '其他话术'}]}
    window.refresh_group_list()
    popup = QuickSelectPopup(window)
    for widget in (window, popup):
        widget.show()
        qapp.processEvents()
        view = widget.entry_list
        rect = view.visualItemRect(view.item(0))
        prefix = max(view.fontMetrics().horizontalAdvance(f'{n}. ') for n in range(1, 10)) if widget is popup else 0
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton,
                         pos=QPoint(rect.left() + 14 + prefix, rect.top() + 8))
        assert widget.search_edit.text() == title
        assert widget.isVisible() and view.count() == 1
        widget.hide()
    popup.deleteLater()
    window.deleteLater()


def test_search_matches_chinese_text_beyond_preview_in_all_windows(qapp):
    from widgets.quick_select import QuickSelectPopup
    from widgets.search_widget import FloatingSearchWidget

    window = LayoutOnlyWindow()
    window.group_order = ['售后']
    window.data = {'售后': [{'html_content': f'<p>{"甲" * 60}退款</p>', 'tags': []}]}
    popup = QuickSelectPopup(window)
    floating = FloatingSearchWidget(window)
    floating.pending_search_text = '退款'

    window.refresh_entry_list('退款')
    popup._refresh_entries('退款')

    for results in (window.entry_list, popup.entry_list):
        assert results.count() == 1
        assert results.item(0).text().endswith('甲...')
    from widgets.entry_delegate import EntryDelegate
    window.settings = {}
    floating.set_orientation('右侧')
    for results in (window.entry_list, popup.entry_list, floating.result_list):
        assert '退款' in results.item(0).data(EntryDelegate.DETAILS)
        assert '退款' in results.item(0).data(EntryDelegate.HIGHLIGHT_TERMS)


def test_add_in_search_retries_same_draft_and_preserves_filter(qapp, monkeypatch):
    from PyQt6.QtWidgets import QDialog
    import main_window

    window = LayoutOnlyWindow()
    window.settings = {}
    window.group_order = ['一组']
    window.data = {'一组': [{'html_content': '旧内容', 'tags': []}]}
    window.refresh_group_list()
    window.search_edit.setText('新内容')
    assert window.entry_list.count() == 0
    assert window.empty_label.text() == '没有找到匹配的话术'
    outcomes = iter([False, True])
    attempts = []

    def save(data, order, settings):
        attempts.append(data['一组'][-1]['html_content'])
        assert len(window.data['一组']) == 1
        return next(outcomes)

    class Draft:
        DialogCode = QDialog.DialogCode

        def __init__(self, **kwargs):
            self.attempt = 0

        def exec(self):
            self.attempt += 1
            return self.DialogCode.Accepted

        def get_html_content(self):
            return f'新内容{self.attempt}'

        def get_tags(self):
            return []

    monkeypatch.setattr(main_window, 'RichHuashuEditDialog', Draft)
    monkeypatch.setattr(window, '_save_document', save)
    window.add_entry()
    assert attempts == ['新内容1', '新内容2']
    assert window.search_edit.text() == '新内容'
    assert window.entry_list.count() == 1
    assert '新内容2' in window.entry_list.currentItem().text()
    assert window.move_up_btn.isEnabled()
    assert not window.move_down_btn.isEnabled()


def test_drop_preserves_visible_order_and_failure_keeps_original(qapp, monkeypatch):
    from types import SimpleNamespace
    from PyQt6.QtCore import QPointF

    window = LayoutOnlyWindow()
    window.settings = {}
    window.group_order = ['A', 'B', 'C']
    original = {g: [{'html_content': f'条目{n}', 'tags': []} for n in nums]
                for g, nums in zip(window.group_order, [[1, 2, 3], [4], []])}
    window.data = original
    window.refresh_group_list()
    window.search_edit.setText('条目')
    for row in (3, 2, 0):
        window.entry_list.item(row).setSelected(True)
    target = window.group_list.visualItemRect(window.group_list.item(2)).center()
    decisions = []
    event = SimpleNamespace(source=lambda: window.entry_list, position=lambda: QPointF(target),
                            accept=lambda: decisions.append(True), ignore=lambda: decisions.append(False))
    outcomes = iter([False, True])
    monkeypatch.setattr(window, '_save_document', lambda *args: next(outcomes))
    monkeypatch.setattr(window, '_create_pre_action_snapshot', lambda: 'snapshot.json')
    window._group_drop_event(event)
    assert window.data is original
    assert len(window.entry_list.selectedItems()) == 3
    window._group_drop_event(event)
    assert decisions == [False, True]
    assert [e['html_content'] for e in window.data['C']] == ['条目1', '条目3', '条目4']
    assert [e['html_content'] for e in window.data['A']] == ['条目2']
    assert window.data['B'] == []


def test_search_menu_locates_exact_entry_and_can_edit_it(qapp, monkeypatch):
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QMenu

    window = LayoutOnlyWindow()
    target = '售后/退款'
    window.group_order = ['售前', '售后', target]
    window.data = {
        '售前': [{'title': '退款指南'}], '售后': [],
        target: [*({'title': f'无关话术{row}'} for row in range(40)), {'title': '退款指南', 'pinned': True}],
    }
    window.refresh_group_list()
    window.show()
    window.search_edit.setText('退款')
    window.favorite_filter_btn.setChecked(True)
    window.entry_list.setCurrentRow(0)
    qapp.processEvents()

    def locate(menu, _pos):
        action = next(action for action in menu.actions() if action.text() == '定位到原分组')
        assert action.isEnabled()
        action.trigger()

    monkeypatch.setattr(QMenu, 'exec', locate)
    window._entry_actions_menu(QPoint())
    assert window.get_current_group() == target
    assert not window.search_edit.text() and not window.favorite_filter_btn.isChecked()
    assert window.entry_list.currentRow() == 40
    assert window._selected_entry_positions() == {target: {40}}
    assert window.entry_list.visualItemRect(window.entry_list.currentItem()).intersects(window.entry_list.viewport().rect())

    edited = []
    monkeypatch.setattr(window, '_edit_group_entry', lambda group, row: edited.append((group, row)))

    def edit(menu, _pos):
        next(action for action in menu.actions() if action.text() == '编辑话术…').trigger()

    monkeypatch.setattr(QMenu, 'exec', edit)
    window._entry_actions_menu(QPoint())
    assert edited == [(target, 40)]
    window.deleteLater()


def test_dock_search_stops_at_display_limit(qapp, monkeypatch):
    import widgets.search_widget as search

    window = LayoutOnlyWindow()
    window.group_order = ['A']
    window.data = {'A': [{'html_content': str(i), 'tags': []} for i in range(100)]}
    floating = search.FloatingSearchWidget(window)
    visited = []
    def preview(html):
        visited.append(html)
        return html
    monkeypatch.setattr('services.search_service.extract_preview', preview)
    assert floating._collect_results(0) == []
    assert len(floating._collect_results(15)) == len(visited) == 15


def test_title_bar_paints_light_background(qapp):
    window = LayoutOnlyWindow()
    from widgets.theme import TINT
    image = window.title_bar.grab().toImage()
    assert image.pixelColor(image.width() // 2, 2).name() == TINT

def test_theme_reaches_main_list_and_dialog_controls(qapp):
    from PyQt6.QtGui import QPalette
    from PyQt6.QtWidgets import QInputDialog, QLineEdit, QTabWidget
    from widgets.settings_dialog import SettingsDialog
    from widgets.theme import CANVAS, SURFACE, SELECTED, INK

    window = LayoutOnlyWindow()
    settings = SettingsDialog({}, window)
    group_dialog = QInputDialog(window)
    group_dialog.setInputMode(QInputDialog.InputMode.TextInput)
    for dialog in (group_dialog, settings):
        dialog.ensurePolished()
        assert dialog.palette().window().color().name() == CANVAS
    main_image = window.grab().toImage()
    assert main_image.pixelColor(3, main_image.height() - 4).name() == CANVAS
    tabs = settings.findChild(QTabWidget)
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        page_image = tabs.currentWidget().viewport().grab().toImage()
        assert page_image.pixelColor(3, page_image.height() // 2).name() == CANVAS
    for control in (window.search_edit, group_dialog.findChild(QLineEdit), settings.dock_width_spin):
        control.ensurePolished()
        palette = control.palette()
        assert palette.base().color().name() == SURFACE
        assert palette.color(QPalette.ColorRole.Highlight).name() == SELECTED
        assert palette.color(QPalette.ColorRole.HighlightedText).name() == INK


def test_color_themes_apply_to_open_windows_and_round_trip_settings(qapp, tmp_path):
    from PyQt6.QtGui import QPalette
    from services.data_store import atomic_write_json, build_document, load_json_document
    from widgets.app_ui import toolbar_icon
    from widgets.quick_select import QuickSelectPopup
    from widgets.search_widget import FloatingSearchWidget
    from widgets.settings_dialog import SettingsDialog
    from widgets.theme import THEMES, apply_theme, current_theme_name

    window = LayoutOnlyWindow()
    window.data, window.group_order = {'演示': [{'title': '话术'}]}, ['演示']
    window.settings = {'list_font_size': 11}
    window.quick_popup = QuickSelectPopup(window)
    window.floating_search = FloatingSearchWidget(window)
    settings = SettingsDialog({}, window)
    old_icon = window.floating_search.search_action.icon().cacheKey()
    path = tmp_path / 'theme.json'

    try:
        combo = settings.theme_combo
        assert [combo.itemData(row) for row in range(combo.count())] == [
            'light', 'dark', 'lavender', 'teal', 'amber', 'berry',
        ]
        assert all(not combo.itemIcon(row).isNull() for row in range(combo.count()))
        for key in ('dark', 'light', 'lavender', 'teal', 'amber', 'berry'):
            combo.setCurrentIndex(combo.findData(key))
            atomic_write_json(path, build_document(window.data, window.group_order, settings.get_settings()))
            window.settings['theme'] = load_json_document(path)['settings']['theme']
            window._apply_appearance()
            qapp.processEvents()
            assert current_theme_name() == key
            colors = THEMES[key]
            for view in (window, window.quick_popup, window.floating_search, settings):
                view.ensurePolished()
                assert view.palette().window().color().name() == colors['CANVAS'], type(view).__name__
            for control in (window.entry_list, window.quick_popup.entry_list, window.floating_search.result_list):
                control.ensurePolished()
                assert control.palette().color(QPalette.ColorRole.Highlight).name() == colors['SELECTED']
            for edit in (window.search_edit, window.quick_popup.search_edit, window.floating_search.search_edit):
                edit.ensurePolished()
                placeholder = edit.palette().color(QPalette.ColorRole.PlaceholderText)
                assert placeholder.name() == colors['MUTED'] and placeholder.alpha() == 255
            send = window.floating_search.direct_send_button
            send.ensurePolished()
            assert send.palette().buttonText().color().name() == colors.get('SEND_FG', colors['ACCENT'])
            image = send.grab().toImage()
            assert image.pixelColor(6, image.height() // 2).name() == colors.get('SEND_BG', colors['TINT'])
            assert window.quick_popup.search_action.icon().cacheKey() == toolbar_icon('quick').cacheKey()
            assert window.floating_search.search_action.icon().cacheKey() == toolbar_icon('search').cacheKey()
            assert window.floating_search.search_action.icon().cacheKey() != old_icon
            old_icon = window.floating_search.search_action.icon().cacheKey()
            assert 'font-size: 11pt;' in qapp.styleSheet()

        assert SettingsDialog({'theme': 'unknown'}, window).theme_combo.currentData() == 'light'
        assert SettingsDialog({'theme': 'amber'}, window).theme_combo.currentData() == 'amber'
        assert SettingsDialog({'theme': 'berry'}, window).theme_combo.currentText() == '莓红'
        window.settings['theme'] = 'unknown'
        window._apply_appearance()
        assert current_theme_name() == 'light'
    finally:
        window.quick_popup.deleteLater()
        window.floating_search.deleteLater()
        window.deleteLater()
        apply_theme(qapp, 'light')


def test_native_dialog_caption_matches_title_bar(qapp, monkeypatch):
    import ctypes
    import sys
    import pytest
    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QInputDialog
    from widgets.theme import THEMES, apply_theme

    if (sys.platform != 'win32' or sys.getwindowsversion().build < 22000
            or qapp.platformName() != 'windows'):
        pytest.skip('需要支持原生标题栏配色的 Windows 桌面')
    calls = []
    set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute

    def record(hwnd, attribute, pointer, size):
        result = set_attribute(hwnd, attribute, pointer, size)
        value = ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint32)).contents.value
        color = QColor(value & 255, (value >> 8) & 255, (value >> 16) & 255)
        calls.append((attribute, value if attribute == 20 else color.name(), result))
        return result

    monkeypatch.setattr(ctypes.windll.dwmapi, 'DwmSetWindowAttribute', record)
    try:
        for key in ('light', 'dark', 'amber', 'berry'):
            apply_theme(qapp, key)
            dialog = QInputDialog()
            dialog.show()
            qapp.processEvents()
            colors = THEMES[key]
            dark_mode = [(20, 1, 0)] if key == 'dark' else []
            assert calls == [*dark_mode, (35, colors['TINT'], 0), (36, colors['INK'], 0)]
            dialog.close()
            calls.clear()
    finally:
        apply_theme(qapp, 'light')


def test_home_toolbar_icons_and_window_identity(qapp):
    from PyQt6.QtWidgets import QLabel, QPushButton
    from widgets.settings_dialog import SettingsDialog

    window = LayoutOnlyWindow()
    assert not window.windowIcon().isNull()
    assert not any(button.text() == '⋯' for button in window.findChildren(QPushButton))
    assert not window.title_bar.icon_label.pixmap().isNull()
    settings = SettingsDialog({}, window)
    assert settings.windowIcon().cacheKey() == window.settings_btn.icon().cacheKey()
    assert settings.windowIcon().cacheKey() != window.windowIcon().cacheKey()
    assert not any(label.text() == '分组' for label in window.findChildren(QLabel))
    images = []
    for button, name in ((window.add_group_btn, '新建分组'), (window.add_entry_btn, '新建话术'),
                         (window.ai_btn, 'AI 辅助回复'),
                         (window.settings_btn, '设置')):
        assert button.text() == ''
        assert button.toolTip() == button.accessibleName() == name
        image = button.icon().pixmap(36, 36).toImage()
        assert not image.isNull()
        assert any(image.pixelColor(x, y).alpha() for x in range(36) for y in range(36))
        assert image not in images
        images.append(image)


def test_new_group_dialog_uses_chinese_buttons(qapp, tmp_path, monkeypatch):
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QDialogButtonBox

    monkeypatch.chdir(tmp_path)
    window = LayoutOnlyWindow()
    window.data, window.settings, window.group_order = {}, {}, []
    buttons = []
    def finish_dialog():
        dialog = qapp.activeModalWidget()
        box = dialog.findChild(QDialogButtonBox)
        ok = box.button(QDialogButtonBox.StandardButton.Ok)
        cancel = box.button(QDialogButtonBox.StandardButton.Cancel)
        buttons.extend([ok.text(), cancel.text()])
        if window.group_order:
            cancel.click()
        else:
            dialog.setTextValue('示例分组')
            ok.click()

    QTimer.singleShot(0, finish_dialog)
    window.add_group_btn.click()
    QTimer.singleShot(0, finish_dialog)
    window.rename_group()
    assert buttons == ['确定', '取消'] * 2
    assert window.group_order == ['示例分组']


def test_legacy_hotkeys_do_not_register_or_appear_in_lists(qapp, monkeypatch):
    from unittest.mock import Mock
    from widgets.entry_delegate import EntryDelegate
    window = LayoutOnlyWindow()
    key = '<ctrl>+<alt>+q'
    window.settings = {'trigger_type': 'keyboard', 'trigger_key': key, 'dock_hotkey': '<ctrl>+d'}
    window.group_order = ['售后']
    window.data = {'售后': [{'html_content': '退款', 'hotkey': key}]}
    window.refresh_group_list()
    assert key not in window.entry_list.item(0).data(EntryDelegate.DETAILS)
    factory = Mock(side_effect=lambda *args: Mock())
    monkeypatch.setattr('main_window.HotKeyListenerThread', factory)
    window.hotkey_listener = None
    window._setup_hotkey()
    factory.assert_called_once_with(window.settings, window)
    assert window.data['售后'][0]['hotkey'] == key


def test_dock_scope_and_empty_states(qapp, tmp_path, monkeypatch):
    from widgets.search_widget import FloatingSearchWidget
    monkeypatch.chdir(tmp_path)
    window = LayoutOnlyWindow()
    window.settings = {'dock_position': '右侧'}
    window.data = {'售前': [], '售后': [{'html_content': '退款'}]}
    window.group_order = list(window.data)
    dock = FloatingSearchWidget(window)
    dock.set_orientation('右侧')
    dock.show()
    dock.group_combo.setCurrentIndex(dock.group_combo.findData('售前'))
    assert dock.empty_label.isVisible() and dock.empty_label.text() == '本组暂无话术'
    dock.search_edit.setText('退款')
    dock._do_search()
    assert dock.scope_label.isVisible() and dock.scope_label.text() == '全部分组搜索'
    assert dock.result_list.count() == 1 and dock.result_list.isVisible()
    dock.search_edit.setText('无此内容')
    dock._do_search()
    assert dock.empty_label.isVisible() and dock.empty_label.text() == '没有匹配的话术'
    dock.search_edit.clear()
    assert dock.group_combo.currentData() == '售前' and not dock.scope_label.isVisible()
    dock.set_orientation('底部')
    assert not dock.empty_label.isVisible()
    dock.close()


def test_settings_tabs_and_legacy_hotkey_reuse(qapp):
    from PyQt6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QTabWidget
    from widgets.settings_dialog import SettingsDialog
    window = LayoutOnlyWindow()
    key = '<ctrl>+<alt>+q'
    window.data = {'售后': [{'html_content': '退款', 'hotkey': key}]}
    window.group_order = ['售后']
    dialog = SettingsDialog({
        'trigger_type': 'keyboard', 'trigger_key': key, 'dock_hotkey': key,
        'paste_images_as_bitmap': False,
    }, window)
    tabs = dialog.findChild(QTabWidget)
    assert [tabs.tabText(i) for i in range(tabs.count())] == ['快捷与通用', '吸附', 'AI 辅助', '数据与备份']
    icons = [tabs.tabIcon(i).pixmap(18, 18).toImage() for i in range(tabs.count())]
    for index, icon in enumerate(icons):
        assert any(icon.pixelColor(x, y).alpha() for x in range(18) for y in range(18))
        assert icon not in icons[:index]
    dialog.show()
    assert dialog.trigger_combo.y() < dialog.key_edit.y()
    assert dialog.send_mode_combo.y() < dialog.theme_combo.y() < dialog.font_size_spin.y()
    assert '图片按剪贴板粘贴' not in {check.text() for check in dialog.findChildren(QCheckBox)}
    assert 'paste_images_as_bitmap' not in dialog.get_settings()
    tabs.setCurrentIndex(1)
    assert dialog.dock_pos_combo.currentText() == '右侧'
    assert dialog.dock_width_spin.isVisible()
    dialog.dock_pos_combo.setCurrentText('底部')
    assert not dialog.dock_width_spin.isVisible()
    assert not dialog.dock_form.labelForField(dialog.dock_width_spin).isVisible()
    assert [dialog.dock_filter_combo.itemText(i) for i in range(dialog.dock_filter_combo.count())] == ['全部应用', '自定义应用']
    dialog.dock_filter_combo.setCurrentIndex(dialog.dock_filter_combo.findData('custom'))
    assert dialog.dock_processes_widget.isVisible()
    assert 'dock_hotkey' not in dialog.get_settings()
    tabs.setCurrentIndex(2)
    dialog.ai_enabled_check.setChecked(True)
    assert dialog.ai_prompt_edit.isVisible()
    assert dialog.ai_prompt_edit.height() >= dialog.fontMetrics().lineSpacing() * 5
    assert dialog.ai_base_url_edit.y() < dialog.ai_model_edit.y() < dialog.ai_key_edit.y()
    tabs.setCurrentIndex(3)
    backup = dialog.backup_section
    assert backup.enabled_check.y() < backup.time_edit.y() < backup.keep_spin.y()
    buttons = dialog.findChild(QDialogButtonBox)
    next(button for button in buttons.buttons()
         if buttons.buttonRole(button) == QDialogButtonBox.ButtonRole.AcceptRole).click()
    assert dialog.result() == QDialog.DialogCode.Accepted


def test_lazy_rows_context_selection_drag_and_cache_limit(qapp, monkeypatch):
    from PyQt6.QtCore import Qt
    from widgets import entry_delegate
    window = LayoutOnlyWindow()
    window.data = {'组': [{'html_content': f'测试{i}', 'tags': ['临时']} for i in range(3000)]}
    window.group_order = ['组']
    window.refresh_group_list()
    window.show()
    qapp.processEvents()
    view = window.entry_list
    assert view.count() == 3000 and len(view.model()._rows) < 100
    assert window._select_entry('组', 2999)
    assert view.currentItem().data(Qt.ItemDataRole.UserRole) == 2999
    assert view.currentItem().toolTip() == '测试2999'
    view.item(0).setSelected(True)
    monkeypatch.setattr(window, '_entry_actions_menu', lambda _: None)
    window._show_entry_context_menu(view.visualItemRect(view.currentItem()).center())
    assert window._selected_entry_positions() == {'组': {0, 2999}}
    mime = view.model().mimeData(view.selectedIndexes())
    assert any(mime.hasFormat(fmt) for fmt in window.group_list.model().mimeTypes())
    for row in range(300):
        assert view.item(row).data(entry_delegate.EntryDelegate.PREVIEW) == f'测试{row}'
    assert len(view.model()._rows) <= 256
    window.hide()
    window.deleteLater()
