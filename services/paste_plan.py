"""按正文顺序生成粘贴操作，校验附件并在一次队列内复用图片。"""
import os
import re

from PyQt6.QtGui import QImage, QTextDocumentFragment

from services.media_paths import media_identity, resolve_media_path
from services.media_references import PASTE_MEDIA_RE, media_value, is_media_reference
from services.search_service import normalize_legacy_reply_breaks


class PasteMedia:
    """限制整个队列保留的解码图片大小。超出预算时仍预检，执行阶段再读取。"""

    def __init__(self, base_dir, budget=32 * 1024**2):
        self.base_dir = base_dir
        self._root = None
        self.remaining = budget
        self._versions = {}
        self._images = {}

    def _version(self, path):
        try:
            if self._root is None:
                self._root = os.path.realpath(self.base_dir)
            version = media_identity(self._root, path)
        except OSError as exc:
            raise ValueError(f'无法读取附件「{os.path.basename(path)}」，已停止粘贴。') from exc
        if self._versions.get(path, version) != version:
            raise ValueError(f'附件「{os.path.basename(path)}」已变化，已停止粘贴。')
        return version

    @staticmethod
    def _check_readable(path):
        with open(path, 'rb') as stream:
            stream.read(1)

    def _read(self, kind, path):
        if kind == 'file':
            self._check_readable(path)
            return None
        image = QImage(path)
        if image.isNull():
            raise ValueError(f'无法读取附件「{os.path.basename(path)}」，已停止粘贴。')
        return image

    def prepare(self, kind, path):
        version = self._version(path)
        if kind == 'image' and path in self._images:
            return
        image = self._read(kind, path)
        self._versions[path] = version
        if image is not None and image.sizeInBytes() <= self.remaining:
            self._images[path] = image
            self.remaining -= image.sizeInBytes()

    def load(self, kind, path):
        self._version(path)
        if kind == 'image' and path in self._images:
            # 即便命中缓存，仍确认原文件可读。
            self._check_readable(path)
            return self._images[path]
        return self._read(kind, path)


def build_paste_operations(html_content, media_dir, *, auto_enter=False, normalize_legacy_breaks=True, media=None):
    """按顺序粘贴富文本、图片和文件，仅在直发模式下追加一次回车。"""
    html = html_content or ''
    if normalize_legacy_breaks:
        html = normalize_legacy_reply_breaks(html)
    abs_base = os.path.abspath(media_dir)
    operations = []
    cursor = 0
    for match in PASTE_MEDIA_RE.finditer(html):
        source = media_value(match)
        kind = 'file' if match.group(0)[:2].lower() == '<a' else 'image'
        full_path = resolve_media_path(abs_base, source)
        if not full_path:
            if media is not None and (is_media_reference(source) or os.path.isabs(source)
                                      or source.startswith(('../', '/', 'file:'))):
                raise ValueError('附件路径无效，已停止粘贴。')
            continue
        if media is not None:
            media.prepare(kind, full_path)
        _append_html_operation(operations, html[cursor:match.start()])
        operations.append((kind, full_path))
        cursor = match.end()
    _append_html_operation(operations, html[cursor:])
    if auto_enter and operations:
        operations.append(('enter',))
    return operations


def _append_html_operation(operations, html_fragment):
    if not html_fragment:
        return
    fragment = QTextDocumentFragment.fromHtml(html_fragment)
    plain = fragment.toPlainText()
    if not plain and not re.search(r'<img\b', html_fragment, re.IGNORECASE):
        return
    # 分割点可能位于完整 Qt HTML 文档中间，重新序列化为独立有效片段。
    operations.append(('html', fragment.toHtml(), plain))
