"""输入时合并查询，程序设置关键词和快捷选择时立即刷新。"""
from time import perf_counter

from PyQt6.QtCore import QCoreApplication, QThread, QTimer
from services.search_service import (
    PINYIN_AVAILABLE, extract_preview, iter_matching_entries, matches_fields,
    pinyin_fields, split_search_terms,
)


ASYNC_THRESHOLD = 500


class SearchDelay(QTimer):
    def __init__(self, edit, results, refresh):
        super().__init__(edit)
        self.setSingleShot(True)
        self.edit, self.results, self.refresh = edit, results, refresh
        self.timeout.connect(self.flush)
        edit.textEdited.connect(self._typing)
        edit.textChanged.connect(self._changed)

    def _typing(self, text):
        self.results.search_task.stop()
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


class _SearchBatch(QThread):
    """线程只读取不可变的字符串和元组，不访问话术字典、Qt 控件或富文本。"""

    def __init__(self, fields, terms, limit):
        app = QCoreApplication.instance()
        super().__init__(app)
        self.fields, self.terms, self.limit = fields, terms, limit
        self.hits = []
        app.aboutToQuit.connect(self.shutdown)

    def shutdown(self):
        self.requestInterruption()
        self.wait()

    def run(self):
        for i, fields in enumerate(self.fields):
            if self.isInterruptionRequested():
                return
            if not self.terms:
                for _ in pinyin_fields(*fields):
                    if self.isInterruptionRequested():
                        return
            elif matches_fields(*fields, self.terms):
                self.hits.append(i)
                if self.limit and len(self.hits) >= self.limit:
                    break


class SearchTask(QTimer):
    """主线程分段提取纯文本，上一批完成后再提交下一批。新查询立即废弃旧结果。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setSingleShot(True)
        self.timeout.connect(self._step)
        self.worker = None
        self.done = None

    @property
    def pending(self):
        return self.done is not None

    def stop(self):
        super().stop()
        if self.worker is not None:
            self.worker.requestInterruption()
            self.worker = None
        self.done = None
        self.entries = iter(())
        self.batch = []
        self.results = []

    def search(self, data, groups, query, done, *, favorites_only=False, limit=None):
        self.stop()
        terms = split_search_terms(query)
        if (not PINYIN_AVAILABLE or not any(t.isascii() for t in terms)
                or sum(map(len, data.values())) < ASYNC_THRESHOLD):
            return False
        # 先按原顺序（或常用顺序）生成候选，匹配后仍保留原分组和下标。
        entries = iter_matching_entries(data, groups, '', favorites_only=favorites_only, defer_preview=True)
        self._begin(entries, terms, done, limit)
        return True

    def _begin(self, entries, terms, done, limit=None):
        self.entries, self.terms = entries, terms
        self.done, self.limit = done, limit
        self.start(0)

    def _step(self):
        if not self.terms and self.parent()._paste_target_hwnd:
            self.start(25)
            return
        deadline = perf_counter() + 0.004
        fields = []
        self.batch = []
        for group, index, entry, _ in self.entries:
            html = entry.get('html_content', '')
            if self.terms or len(html) <= 2048:
                plain = extract_preview(html)
                fields.append((plain, entry.get('title', ''), tuple(entry.get('tags', ()))))
                if self.terms:
                    self.batch.append((group, index, entry, plain))
            if len(fields) >= (512 if self.terms else 64) or perf_counter() >= deadline:
                if not fields:
                    self.start(1)
                    return
                break
        if not fields:
            self._finish()
            return
        remaining = self.limit - len(self.results) if self.limit else None
        self.worker = _SearchBatch(tuple(fields), tuple(self.terms), remaining)
        self.worker.finished.connect(self._received)
        self.worker.finished.connect(self.worker.deleteLater)
        self.worker.start(QThread.Priority.NormalPriority if self.terms else QThread.Priority.LowPriority)

    def _received(self):
        if self.worker is None or self.sender() is not self.worker:
            return
        worker, self.worker = self.worker, None
        self.results.extend(self.batch[i] for i in worker.hits)
        if self.limit and len(self.results) >= self.limit:
            self._finish()
        else:
            self.start(0 if self.terms else 15)

    def _finish(self):
        done, results = self.done, self.results
        self.stop()
        if done:
            done(results)


class SearchWarmup(SearchTask):
    def rebuild(self):
        self.stop()
        data = self.parent().data
        if PINYIN_AVAILABLE and sum(map(len, data.values())) >= ASYNC_THRESHOLD:
            self._begin(iter_matching_entries(data, tuple(data), '', defer_preview=True), (), None)
