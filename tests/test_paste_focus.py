import sys
from types import SimpleNamespace

import pytest

from services import clipboard_service
from widgets import paste_controller


class FakeTime:
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.mark.parametrize('restore_focus', [True, False])
def test_paste_requires_original_focus_before_sending(monkeypatch, restore_focus):
    controller = paste_controller.PasteControllerMixin()
    controller._paste_target_hwnd = 20
    controller._paste_target_focus_hwnd = 21
    fake_time = FakeTime()
    calls = {'activate': 0, 'send': 0, 'post': 0}

    def post(*_args):
        calls['post'] += 1

    monkeypatch.setattr(paste_controller, 'time', fake_time)
    monkeypatch.setitem(sys.modules, 'win32gui', SimpleNamespace(PostMessage=post))
    monkeypatch.setattr(
        paste_controller,
        '_ctypes',
        SimpleNamespace(
            windll=SimpleNamespace(
                user32=SimpleNamespace(GetClipboardSequenceNumber=lambda: 42),
                kernel32=SimpleNamespace(),
            )
        ),
    )

    def activate(*_args, **_kwargs):
        calls['activate'] += 1
        return True

    def focus_restored(*_args, **_kwargs):
        return restore_focus and fake_time.now >= 0.05

    def send(_user32):
        calls['send'] += 1
        return True

    monkeypatch.setattr(paste_controller, 'activate_window', activate)
    monkeypatch.setattr(paste_controller, 'target_focus_restored', focus_restored)
    monkeypatch.setattr(paste_controller, 'send_ctrl_v', send)

    controller._paste_sequence_id = 1
    controller._clipboard_version = paste_controller.clipboard_sequence()
    monkeypatch.setattr(controller, '_target_available', lambda gui: True)
    failures = []
    monkeypatch.setattr(controller, '_abort_paste', failures.append)
    monkeypatch.setattr(controller, '_run_next_paste_operation', lambda seq: None)

    def schedule(delay, callback):
        fake_time.sleep(delay / 1000)
        callback()

    monkeypatch.setattr(paste_controller, 'QTimer', SimpleNamespace(singleShot=schedule))
    controller._with_focus(1, False, 0)
    assert bool(failures) is not restore_focus

    if restore_focus:
        assert fake_time.now >= 0.1
        assert calls == {'activate': 1, 'send': 1, 'post': 0}
    else:
        assert fake_time.now >= 0.35
        assert calls == {'activate': 2, 'send': 0, 'post': 0}


def test_paste_without_target_does_not_start_queue(monkeypatch):
    controller = paste_controller.PasteControllerMixin()
    monkeypatch.setattr(
        controller, '_run_next_paste_operation',
        lambda *_: pytest.fail('未获取目标窗口时不应启动粘贴队列'),
    )

    controller._do_paste_text('<p>测试文本</p>')


@pytest.mark.parametrize('html', [
    '<p>第一句[分段]第二句</p>',
    '<p>第一句<br />第二句</p>',
    '<p>第一句</p><p>第二句</p>',
])
@pytest.mark.parametrize('auto_enter', [False, True])
def test_build_paste_operations_preserves_line_breaks_without_sending_early(html, auto_enter):
    controller = paste_controller.PasteControllerMixin()
    ops = controller._build_paste_operations(html, auto_enter=auto_enter)
    assert [op[0] for op in ops] == (['html', 'enter'] if auto_enter else ['html'])
    assert ops[0][2] == '第一句\n第二句'


def test_legacy_reply_break_outside_attachment_link(tmp_path, monkeypatch):
    from services.search_service import normalize_legacy_reply_breaks

    monkeypatch.chdir(tmp_path)
    attachment = tmp_path / 'media_files' / 'files' / '[分段].txt'
    attachment.parent.mkdir(parents=True)
    attachment.write_text('旧附件', encoding='utf-8')
    link = '<a href="files/[分段].txt">[分段].txt</a>'
    html = f'<p>第一句[分段]第二句{link}</p>'
    assert normalize_legacy_reply_breaks(html) == f'<p>第一句<br />第二句{link}</p>'
    ops = paste_controller.PasteControllerMixin()._build_paste_operations(html, auto_enter=True)
    assert [op[0] for op in ops] == ['html', 'file', 'enter']
    assert ops[0][2] == '第一句\n第二句'
    assert ops[1][1] == str(attachment)


def test_clipboard_snapshot_and_restore(qapp):
    if qapp.platformName() != 'offscreen':
        pytest.skip('仅在独立 Qt 剪贴板中执行剪贴板恢复验证')
    from PyQt6.QtWidgets import QApplication

    clipboard = QApplication.clipboard()
    clipboard.setText('原始订单号12345')
    snapshot = clipboard_service.snapshot_clipboard()
    clipboard.setText('被话术覆盖的文本')
    assert clipboard.text() == '被话术覆盖的文本'
    clipboard_service.restore_clipboard(snapshot)
    assert clipboard.text() == '原始订单号12345'


def test_queue_rejects_switched_focus_and_cancels_remaining_tasks():
    from services.paste_queue import PasteQueue, PasteTask

    a, b, c = (PasteTask([('html', text)], 10, 11, None) for text in 'ABC')
    queue = PasteQueue(a)
    with pytest.raises(ValueError):
        queue.append(PasteTask([], 10, 12, None))
    queue.append(b)
    queue.append(c)
    assert queue.complete(success=True) is b
    assert queue.complete(success=False) is None
    assert not queue.pending
    with pytest.raises(ValueError):
        queue.append(a)
