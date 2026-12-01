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

    assert window.entry_list.count() == 1
    assert window.entry_list.item(0).text() == '产品价格  #报价'

    window.refresh_entry_list('退款')
    assert window.entry_list.count() == 1
    result = window.entry_list.item(0)
    assert result.data(window.ENTRY_GROUP_ROLE) == '售后'
    assert result.text() == '[售后] 退款进度  #退款'

    window.deleteLater()
    qapp.processEvents()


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
    assert len(floating._collect_results()) == 1
