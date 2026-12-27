"""输入时合并查询，程序设置关键词和快捷选择时立即刷新。"""
from time import perf_counter

from PyQt6.QtCore import QTimer
from services.search_service import PINYIN_AVAILABLE, get_entry_pinyin_cache


class SearchDelay(QTimer):
    def __init__(self, edit, results, refresh):
        super().__init__(edit)
        self.setSingleShot(True)
        self.edit, self.results, self.refresh = edit, results, refresh
        self.timeout.connect(self.flush)
        edit.textEdited.connect(self._typing)
        edit.textChanged.connect(self._changed)

    def _typing(self, text):
        if text:
            self.results.setEnabled(False)
            self.start(120)

    def _changed(self, text):
        if not text or not self.isActive() or not self.edit.isModified():
            self.flush()

    def flush(self):
        self.stop()
        self.results.setEnabled(True)
        self.refresh(self.edit.text())


class SearchWarmup(QTimer):
    """分批准备普通话术的拼音，限制每轮占用的界面线程时间。"""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.timeout.connect(self._step)
        self.setInterval(25)

    def rebuild(self):
        self.stop()
        self.entries = iter(())
        if PINYIN_AVAILABLE and sum(map(len, self.window.data.values())) >= 500:
            groups = tuple(self.window.data.values())
            self.entries = (entry for entries in groups for entry in entries)
            self.start()

    def _step(self):
        if self.window._paste_target_hwnd:
            return
        deadline = perf_counter() + 0.004
        for entry in self.entries:
            if '_pinyin' not in entry and len(entry.get('html_content', '')) <= 2048:
                get_entry_pinyin_cache(entry)
            if perf_counter() >= deadline:
                return
        self.stop()
