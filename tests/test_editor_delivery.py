"""从主窗口编辑器新增话术，经 JSON 重载，再交给快捷选择和接收控件。"""
from pathlib import Path

import pytest
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QImage, QTextDocumentFragment
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QFileDialog, QMainWindow, QTextEdit

from main_window import KefuHelperApp
from widgets.editor import RichHuashuEditDialog
from widgets.quick_select import QuickSelectPopup


class EditorTestWindow(KefuHelperApp):
    def __init__(self):
        QMainWindow.__init__(self)
        self.data = {'测试': []}
        self.group_order = ['测试']
        self.settings = {}
        self.init_ui()
        self.refresh_group_list()


@pytest.fixture
def add_from_editor(qapp, tmp_path, monkeypatch):
    work = tmp_path / '临时工作 & files'
    work.mkdir()
    monkeypatch.chdir(work)
    files = {}
    for key, filename in [('A', '演示 A&B.txt'), ('B', '第二份.txt')]:
        path = work / filename
        path.write_text(key, encoding='utf8')
        files[key] = path
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.blue)
    files['图片'] = work / '示例图.png'
    assert image.save(str(files['图片']))

    def create(parts):
        window = EditorTestWindow()
        pending = iter(str(files[part]) for part in parts if part in files)
        monkeypatch.setattr(QFileDialog, 'getOpenFileNames', lambda *args: ([next(pending)], ''))
        def enter_content():
            dialog = qapp.activeModalWidget()
            for part in parts:
                if part in files:
                    dialog.insert_file_btn.click()
                else:
                    dialog.content_edit.insertPlainText(part)
            dialog.tags_edit.setText('回归')
            dialog.accept_dialog()
        QTimer.singleShot(0, enter_content)
        window.add_entry_btn.click()
        window.load_data()
        entry, = window.data['测试']
        assert entry['tags'] == ['回归']
        reopened = RichHuashuEditDialog(entry['html_content'], entry['tags'], parent=window)
        html = reopened.get_html_content()
        assert str(work).replace('\\', '/') not in html
        return window, html
    return create


@pytest.mark.parametrize('parts', [
    ['纯文字'], ['A'], ['A', 'B'], ['开头', 'A', '中间', 'B', '结尾'], ['A', '结尾'],
    ['开头', '图片', '结尾'], ['第一行\n第二行'],
])
def test_saved_content_preserves_order_and_file_bytes(add_from_editor, parts):
    window, html = add_from_editor(parts)
    items = []
    for op in window._build_paste_operations(html):
        if op[0] == 'file':
            items.append(Path(op[1]).read_text(encoding='utf8'))
        elif op[0] == 'image':
            assert not QImage(op[1]).isNull()
            items.append('图片')
        else:
            items.append(op[2])
    assert items == parts


@pytest.mark.parametrize(('parts', 'legacy_image_setting', 'auto_enter', 'expected_text'), [
    (['开头', 'A', '中间', 'B', '结尾'], None, False, '开头中间结尾'),
    (['开头', '图片', '中间', 'A', '结尾'], False, True, '开头中间结尾'),
    (['图片'], None, False, ''),
    (['图片', '图片'], True, False, ''),
])
def test_reply_reaches_receiving_editor(
        qapp, add_from_editor, monkeypatch, parts, legacy_image_setting, auto_enter, expected_text):
    # offscreen 使用进程专用剪贴板，避免覆盖桌面用户的剪贴板。
    if qapp.platformName() != 'offscreen':
        pytest.skip('仅在独立 Qt 剪贴板中执行收件验证')
    window, _ = add_from_editor(parts)
    if legacy_image_setting is not None:
        window.settings['paste_images_as_bitmap'] = legacy_image_setting
    if auto_enter:
        window.settings['send_mode'] = 'paste_and_enter'
    received = []
    expected = [*parts, '发送回车'] if auto_enter else parts

    class Receiver(QTextEdit):
        def insertFromMimeData(self, source):
            if source.hasUrls():
                url, = source.urls()
                received.append(Path(url.toLocalFile()).read_text(encoding='utf8'))
            elif source.hasImage():
                image = source.imageData()
                assert not source.hasHtml() and image.pixelColor(0, 0) == Qt.GlobalColor.blue
                received.append('图片')
            else:
                received.append(QTextDocumentFragment.fromHtml(source.html()).toPlainText())
                super().insertFromMimeData(source)

    receiver = Receiver()
    receiver.show()
    def paste_to_receiver():
        QTest.keyClick(receiver, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        return True

    def record_enter():
        received.append('发送回车')
        return True

    monkeypatch.setattr(window, '_with_focus', window._deliver_key)
    monkeypatch.setattr(window, '_paste_ctrl_v', paste_to_receiver)
    monkeypatch.setattr(window, '_send_enter_key', record_enter)
    popup = QuickSelectPopup(window)
    popup.target_hwnd = int(receiver.winId())
    popup.show()
    QTest.keyClick(popup.search_edit, Qt.Key.Key_Return)
    for _ in range(100):
        QTest.qWait(30)
        if received == expected and window._paste_target_hwnd is None:
            break
    assert received == expected
    assert receiver.toPlainText() == expected_text
    assert window._paste_target_hwnd is None


def test_editor_opens_legacy_marker_as_line_break(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QPushButton

    monkeypatch.chdir(tmp_path)
    dialog = RichHuashuEditDialog('<p>第一句[分段]第二句</p>')
    assert all(button.text() != '插入分段符' for button in dialog.findChildren(QPushButton))
    assert dialog.content_edit.toPlainText() == '第一句\n第二句'
    assert '[分段]' not in dialog.get_html_content()


def test_append_after_reopening_attachment(add_from_editor):
    from PyQt6.QtGui import QTextCursor

    window, html = add_from_editor(['A'])
    dialog = RichHuashuEditDialog(html, parent=window)
    dialog.content_edit.moveCursor(QTextCursor.MoveOperation.End)
    QTest.keyClicks(dialog.content_edit, 'after')
    operations = window._build_paste_operations(dialog.get_html_content())
    assert [op[0] for op in operations] == ['file', 'html']
    assert operations[1][2] == 'after'
