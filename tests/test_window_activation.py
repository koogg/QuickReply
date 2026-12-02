import ctypes

from services.window_activation import (
    KEYEVENTF_KEYUP,
    SW_RESTORE,
    VK_CONTROL,
    VK_RETURN,
    VK_V,
    _INPUT,
    activate_window,
    get_focused_window,
    send_ctrl_v,
    send_enter,
    target_focus_restored,
)


class FakeUser32:
    def __init__(self):
        self.attached = []
        self.sent_inputs = []
        self.input_size = None
        self.focus_by_thread = {120: 21}
        self.focused = []

    def GetWindowThreadProcessId(self, hwnd, _process_id):
        return {10: 110, 20: 120, 21: 121, 30: 130}.get(hwnd, 0)

    def GetGUIThreadInfo(self, thread_id, info_pointer):
        focus = self.focus_by_thread.get(thread_id)
        if not focus:
            return False
        info_pointer._obj.hwndFocus = focus
        return True

    def SetFocus(self, hwnd):
        self.focused.append(hwnd)
        self.focus_by_thread[120] = hwnd
        return hwnd

    def AttachThreadInput(self, source, target, attach):
        self.attached.append((source, target, bool(attach)))
        return True

    def SendInput(self, count, inputs, input_size):
        self.input_size = input_size
        self.sent_inputs = [
            (inputs[index].ki.wVk, inputs[index].ki.dwFlags)
            for index in range(count)
        ]
        return count


class FakeKernel32:
    def GetCurrentThreadId(self):
        return 100


class FakeWin32Gui:
    def __init__(self, valid=True, iconic=False):
        self.valid = valid
        self.iconic = iconic
        self.foreground = 10
        self.shown = []
        self.brought_to_top = []

    def IsWindow(self, _hwnd):
        return self.valid

    def GetAncestor(self, hwnd, _flag):
        return 20 if hwnd == 21 else hwnd

    def IsIconic(self, _hwnd):
        return self.iconic

    def ShowWindow(self, hwnd, command):
        self.shown.append((hwnd, command))

    def GetForegroundWindow(self):
        return self.foreground

    def BringWindowToTop(self, hwnd):
        self.brought_to_top.append(hwnd)

    def SetForegroundWindow(self, hwnd):
        self.foreground = hwnd

    def IsChild(self, parent, child):
        return parent == 20 and child == 21


def test_activate_window_restores_and_attaches_input_threads():
    win32gui = FakeWin32Gui(iconic=True)
    user32 = FakeUser32()

    assert activate_window(20, win32gui, user32, FakeKernel32()) is True
    assert (20, SW_RESTORE) in win32gui.shown
    assert win32gui.brought_to_top == [20]
    assert user32.attached == [
        (100, 110, True),
        (100, 120, True),
        (100, 120, False),
        (100, 110, False),
    ]


def test_activate_window_rejects_invalid_handle():
    win32gui = FakeWin32Gui(valid=False)

    assert activate_window(20, win32gui, FakeUser32(), FakeKernel32()) is False
    assert win32gui.shown == []


def test_capture_and_restore_original_child_focus():
    win32gui = FakeWin32Gui()
    user32 = FakeUser32()

    assert get_focused_window(20, win32gui, user32) == 21
    assert activate_window(
        20, win32gui, user32, FakeKernel32(), focus_hwnd=21
    ) is True
    assert user32.focused == [21]
    assert (100, 121, True) in user32.attached
    assert target_focus_restored(20, 21, win32gui, user32) is True


def test_focus_from_another_window_is_not_restored():
    win32gui = FakeWin32Gui()
    user32 = FakeUser32()
    user32.focus_by_thread[120] = 30

    assert get_focused_window(20, win32gui, user32) is None
    assert activate_window(
        20, win32gui, user32, FakeKernel32(), focus_hwnd=30
    ) is True
    assert user32.focused == []


def test_top_level_focus_does_not_count_as_restoring_child_focus():
    win32gui = FakeWin32Gui()
    win32gui.foreground = 20
    user32 = FakeUser32()
    user32.focus_by_thread[120] = 20

    assert target_focus_restored(20, 21, win32gui, user32) is False


def test_send_ctrl_v_uses_one_complete_send_input_batch():
    user32 = FakeUser32()

    assert send_ctrl_v(user32) is True
    assert user32.sent_inputs == [
        (VK_CONTROL, 0),
        (VK_V, 0),
        (VK_V, KEYEVENTF_KEYUP),
        (VK_CONTROL, KEYEVENTF_KEYUP),
    ]
    assert user32.input_size == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)
    assert ctypes.sizeof(_INPUT) == user32.input_size


def test_send_enter_uses_one_send_input_batch():
    user32 = FakeUser32()

    assert send_enter(user32) is True
    assert user32.sent_inputs == [
        (VK_RETURN, 0),
        (VK_RETURN, KEYEVENTF_KEYUP),
    ]
