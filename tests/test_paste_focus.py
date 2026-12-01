import sys
from types import SimpleNamespace

import pytest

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
                user32=SimpleNamespace(),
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

    assert controller._paste_ctrl_v() is restore_focus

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
