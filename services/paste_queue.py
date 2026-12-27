"""同一目标的粘贴任务排队，不依赖 Qt 或 Windows。"""
from collections import deque
from dataclasses import dataclass

MAX_WAITING = 5


@dataclass(frozen=True)
class PasteTask:
    operations: list
    hwnd: int
    focus: int | None
    entry: dict | None


class PasteQueue:
    def __init__(self, active):
        self.active = active
        self.pending = deque()

    def check_target(self, hwnd, focus):
        if self.active is None:
            raise ValueError('粘贴队列已结束')
        if (hwnd, focus) != (self.active.hwnd, self.active.focus):
            raise ValueError('正在向其他窗口粘贴，未加入队列')
        if len(self.pending) >= MAX_WAITING:
            raise ValueError(f'已有 {MAX_WAITING} 条话术等待粘贴，请稍后再试')

    def append(self, task):
        self.check_target(task.hwnd, task.focus)
        self.pending.append(task)

    def complete(self, *, success):
        if not success:
            self.pending.clear()
        self.active = self.pending.popleft() if self.pending else None
        return self.active
