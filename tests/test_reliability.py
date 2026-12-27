"""导入失败、连续粘贴及延迟保存的回归测试。"""
import json
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from PyQt6.QtCore import Qt, QThread
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QMainWindow, QWidget

from main_window import KefuHelperApp
from services import archive_service as archive
from services.data_store import build_document, atomic_write_json, DataValidationError
from widgets import data_manager, paste_controller
from widgets.quick_select import QuickSelectPopup


def package(path, html, files):
    doc = build_document({'组': [{'html_content': html}]}, ['组'], {})
    with ZipFile(path, 'w') as zf:
        zf.writestr('Date.json', json.dumps(doc))
        for name, content in files.items():
            zf.writestr('media_files/' + name, content)
    return doc


def test_media_roundtrip_with_bare_and_escaped_paths(tmp_path):
    root = tmp_path / 'source'
    (root / 'images').mkdir(parents=True)
    (root / 'images/a&b.png').write_bytes(b'one')
    html = '<img src=images/a&amp;b.png><a href="https://example.com">网站</a>'
    document = build_document({'组': [{'html_content': html}]}, ['组'], {})
    path = tmp_path / 'media.zip'
    assert archive.export_backup_zip(path, document, root) == 1
    (root / 'images/a&b.png').write_bytes(b'two')
    result = archive.import_backup_zip(path, {}, [], root)
    assert 'src="images/a&amp;b_1.png"' in result[0]['组'][0]['html_content']
    assert (root / 'images/a&b_1.png').read_bytes() == b'one'
    assert (root / 'images/a&b.png').read_bytes() == b'two'
    with pytest.raises(DataValidationError, match='缺少'):
        archive.export_backup_zip(path, document, tmp_path / 'missing')


@pytest.mark.parametrize('case', ['duplicate', 'count', 'file', 'total', 'json'])
def test_zip_limits(tmp_path, monkeypatch, case):
    path = tmp_path / 'input.zip'
    files = {'files/a': b'abc'}
    if case == 'duplicate':
        files['files/A'] = b'other'
    else:
        key = 'MEMBERS' if case == 'count' else case.upper()
        monkeypatch.setattr(archive, 'MAX_' + key, 1)
    package(path, 'text', files)
    with pytest.raises(DataValidationError):
        archive.inspect_backup_zip(path, tmp_path / 'destination')


@pytest.mark.parametrize('case', ['json', 'zip', 'save'])
def test_import_protects_existing_document_and_files(tmp_path, monkeypatch, case):
    monkeypatch.chdir(tmp_path)
    root = tmp_path / 'media_files'
    (root / 'files').mkdir(parents=True)
    existing = root / 'files/a'
    existing.write_bytes(b'old')
    path = tmp_path / 'input.zip'
    doc = package(path, '<a href="files/a">a</a>', {'files/a': b'new', 'files/b': b'other'})
    if case == 'json':
        path = tmp_path / 'input.json'
        atomic_write_json(path, doc)
    manager = data_manager.DataManagerMixin()
    manager.data, manager.group_order, manager.settings = {'组': []}, ['组'], {}
    assert manager.save_data()
    original = (tmp_path / 'Date.json').read_bytes()
    monkeypatch.setattr(manager, '_ask_import_conflict_strategy', lambda _: 'replace')
    monkeypatch.setattr(data_manager.QFileDialog, 'getOpenFileName', lambda *_: (str(path), ''))
    warnings = []
    monkeypatch.setattr(data_manager.QMessageBox, 'warning', lambda *args: warnings.append(args[1]))
    if case == 'save':
        monkeypatch.setattr(manager, '_save_document', lambda *_: False)
    else:
        monkeypatch.setattr(manager, '_create_pre_action_snapshot', lambda: None)
    (manager.import_data if case == 'json' else manager.import_zip_data)()
    if case == 'save':
        assert list((tmp_path / 'backup').glob('Date_snapshot*.json')) and not warnings
    else:
        assert warnings == ['操作已停止']
    assert manager.data == {'组': []} and (tmp_path / 'Date.json').read_bytes() == original
    assert list((root / 'files').iterdir()) == [existing] and existing.read_bytes() == b'old'


def test_archive_worker_returns_result_and_errors(qapp):
    parent = QWidget()
    assert data_manager.run_archive(parent, '检查', lambda: QThread.currentThread() != qapp.thread())
    with pytest.raises(ZeroDivisionError):
        data_manager.run_archive(parent, '检查', lambda: 1 / 0)
    assert not parent._archive_busy


@pytest.fixture
def queue(qapp, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    if qapp.platformName() != 'offscreen':
        pytest.skip('仅使用独立剪贴板')
    state = SimpleNamespace(calls=[], timer=[], failures=[], usage=[], version=1)
    controller = state.controller = paste_controller.PasteControllerMixin()
    controller.settings = {'restore_clipboard_after_paste': True}
    controller.data = {'组': [{'html_content': 'A'}, {'html_content': 'B'}]}
    controller._notify_paste_failure = state.failures.append
    controller.record_entry_usage = lambda group, index: state.usage.append(index)
    controller._with_focus = controller._deliver_key
    controller._paste_ctrl_v = lambda: state.calls.append(qapp.clipboard().text()) or True
    controller._send_enter_key = lambda: state.calls.append('enter') or True
    qapp.clipboard().setText('原内容')
    monkeypatch.setattr(paste_controller, 'clipboard_sequence', lambda: state.version)
    monkeypatch.setattr(paste_controller, 'QTimer', SimpleNamespace(
        singleShot=lambda delay, callback: state.timer.append(callback)))
    yield state
    qapp.clipboard().clear()


def test_sequential_delivery_and_usage(queue, qapp):
    c = queue.controller
    for entry in c.data['组']:
        c._do_paste_text(entry['html_content'], 1, 2, auto_enter=True, usage_entry=entry)
    c._do_paste_text('其他窗口', 3)
    assert not queue.usage and len(queue.failures) == 1
    while queue.timer:
        queue.timer.pop(0)()
    assert queue.calls == ['A', 'enter', 'B', 'enter']
    assert queue.usage == [0, 1]
    assert qapp.clipboard().text() == '原内容'


@pytest.mark.parametrize('after_first', [True, False])
def test_user_copy_stops_pending_operations(queue, qapp, after_first):
    c = queue.controller
    c._do_paste_text('A', 1, auto_enter=True, usage_entry=c.data['组'][0])
    c._do_paste_text('B', 1)
    if after_first:
        queue.timer.pop(0)()
    qapp.clipboard().setText('新内容')
    queue.version += 1
    while queue.timer:
        queue.timer.pop(0)()
    assert queue.calls == (['A'] if after_first else [])
    assert not queue.usage and queue.failures
    assert qapp.clipboard().text() == '新内容'


def test_queue_bound_and_failure(queue):
    c = queue.controller
    c._paste_ctrl_v = lambda: False
    for i in range(7):
        c._do_paste_text('A', 1, usage_entry=c.data['组'][0])
    assert len(c._paste_queue.pending) == 5 and len(queue.failures) == 1
    while queue.timer:
        queue.timer.pop(0)()
    assert not c._paste_queue.pending and not queue.usage and len(queue.failures) == 2


@pytest.mark.parametrize('media', ['<a href="files/missing.pdf">文件</a>', '<img src=images/bad.png>'])
def test_missing_media_blocks_first_fragment(queue, media):
    queue.controller._do_paste_text('前文' + media + '后文', 1, auto_enter=True)
    assert queue.failures and not queue.timer and not queue.calls


def test_usage_is_coalesced_and_flushed_before_snapshot(qapp, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    window = KefuHelperApp.__new__(KefuHelperApp)
    QMainWindow.__init__(window)
    window.data, window.group_order, window.settings = {'组': [{}]}, ['组'], {}
    assert window.save_data()
    for _ in range(3):
        window.record_entry_usage('组', 0)
    assert window._usage_timer.isActive()
    assert data_manager.load_json_document('Date.json')['data']['组'] == [{}]
    path = window._create_pre_action_snapshot()
    assert data_manager.load_json_document(path)['data']['组'][0]['use_count'] == 3
    assert not window._usage_timer.isActive()
    window.deleteLater()


def test_quick_select_uses_latest_typed_result(qapp):
    calls = []
    parent = SimpleNamespace(group_order=['组'], data={'组': [{'html_content': 'AA'}, {'html_content': 'BB'}]},
                             _do_paste_text=lambda html, **kwargs: calls.append(html))
    popup = QuickSelectPopup(parent)
    popup.show()
    popup.target_hwnd = 1
    QTest.keyClicks(popup.search_edit, 'BB')
    assert popup._search_delay.isActive()
    QTest.keyClick(popup.search_edit, Qt.Key.Key_Return)
    qapp.processEvents()
    assert calls == ['BB']
    popup.deleteLater()


def test_settings_import_reloads_stale_form(qapp, monkeypatch):
    from unittest.mock import Mock
    from PyQt6.QtWidgets import QDialog, QPushButton, QCheckBox
    from widgets.settings_dialog import SettingsDialog

    parent = Mock()
    parent.settings = {'theme': 'light'}
    settings = SettingsDialog(parent.settings, parent_app=parent)

    def load(**kwargs):
        assert kwargs == {'include_settings': True}
        parent.settings = {'theme': 'amber'}

    def press(dialog):
        dialog.findChild(QCheckBox).setChecked(True)
        next(b for b in dialog.findChildren(QPushButton) if b.text() == '导入 JSON…').click()

    parent.import_data.side_effect = load
    monkeypatch.setattr(QDialog, 'exec', press)
    settings._open_data_management()
    assert settings.reload_requested and parent.settings['theme'] == 'amber'
    settings.deleteLater()


def test_search_warmup_pauses_and_does_not_persist(qapp, monkeypatch):
    from widgets import search_input
    from services.data_store import migrate_document

    window = QWidget()
    window.data = {'组': [{'html_content': '订单'} for _ in range(500)]}
    window._paste_target_hwnd = 123
    monkeypatch.setattr(search_input, 'PINYIN_AVAILABLE', True)
    monkeypatch.setattr(search_input, 'get_entry_pinyin_cache', lambda item: item.update(_pinyin={}))
    warmup = search_input.SearchWarmup(window)
    warmup.rebuild()
    warmup._step()
    assert '_pinyin' not in window.data['组'][0]
    window._paste_target_hwnd = None
    while warmup.isActive():
        warmup._step()
    assert '_pinyin' in window.data['组'][-1]
    assert '_pinyin' not in build_document(window.data, ['组'], {})['data']['组'][0]
    assert '_pinyin' not in migrate_document({'data': window.data})['data']['组'][0]
    window.deleteLater()


def test_ai_request_interruption_discards_late_reply(qapp, monkeypatch):
    from threading import Event
    from services import ai_assistant as ai

    release = Event()

    def request(*args):
        release.wait(2)
        return '过期结果', ''

    monkeypatch.setattr(ai, 'request_ai_reply', request)
    worker = ai.AIReplyWorker('', '', '', [], qapp)
    replies = []
    worker.finished_reply.connect(lambda reply, _: replies.append(reply))
    worker.start()
    try:
        assert worker in ai.running_requests(qapp)
        worker.requestInterruption()
    finally:
        release.set()
        assert worker.wait(3000)
        qapp.processEvents()
    assert not replies and worker not in ai.running_requests(qapp)
    worker.deleteLater()


def test_native_focus_timer_on_local_receiver(qapp, monkeypatch):
    from PyQt6.QtWidgets import QTextEdit
    import win32gui
    from ctypes import windll
    from services.window_activation import activate_window, get_focused_window

    if qapp.platformName() != 'windows':
        pytest.skip('仅在 Windows 原生窗口校验焦点，不使用系统剪贴板')
    receiver = QTextEdit()
    receiver.show()
    receiver.activateWindow()
    receiver.setFocus()
    QTest.qWait(100)
    hwnd = int(receiver.winId())
    activate_window(hwnd, win32gui, windll.user32, windll.kernel32)
    QTest.qWait(50)
    foreground = win32gui.GetForegroundWindow()
    controller = paste_controller.PasteControllerMixin()
    controller._paste_target_hwnd = hwnd
    controller._paste_target_focus_hwnd = get_focused_window(hwnd, win32gui, windll.user32)
    controller._paste_sequence_id = 1
    controller._clipboard_version = paste_controller.clipboard_sequence()
    events = []
    controller._abort_paste = events.append
    controller._run_next_paste_operation = lambda _: events.append('done')
    monkeypatch.setattr(paste_controller, 'send_ctrl_v', lambda _: events.append('ready') or True)
    controller._with_focus(1, False, 1)
    assert 'ready' not in events
    QTest.qWait(500)
    receiver.close()
    receiver.deleteLater()
    if foreground == hwnd:
        assert events == ['ready', 'done']
    else:
        assert events == ['目标窗口已变化，已停止粘贴。']


def test_restore_stops_when_snapshot_fails(qapp, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QDialog, QMessageBox, QPushButton

    monkeypatch.chdir(tmp_path)
    manager = KefuHelperApp.__new__(KefuHelperApp)
    QMainWindow.__init__(manager)
    manager.data, manager.group_order, manager.settings = {'保留': []}, ['保留'], {}
    assert manager.save_data()
    original = (tmp_path / 'Date.json').read_bytes()
    atomic_write_json(tmp_path / 'backup/Date_backup_20261201_120000.json',
                      build_document({'其他': []}, ['其他'], {}))
    monkeypatch.setattr(manager, '_create_pre_action_snapshot', lambda: None)
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.StandardButton.Yes)
    warnings = []
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: warnings.append(args[1]))

    def choose(dialog):
        next(b for b in dialog.findChildren(QPushButton) if b.text() == '恢复所选备份').click()

    monkeypatch.setattr(QDialog, 'exec', choose)
    manager.open_backup_restore_dialog()
    assert warnings == ['操作已停止']
    assert manager.data == {'保留': []} and original == (tmp_path / 'Date.json').read_bytes()
    manager.deleteLater()
