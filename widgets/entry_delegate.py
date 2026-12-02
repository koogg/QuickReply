from PyQt6.QtCore import Qt, QSize, QRect
from PyQt6.QtGui import QColor, QFontMetrics

from widgets.theme import current_theme_colors
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem


def _find_highlight_spans(text, terms):
    """查找 text 中所有命中关键词的区间并合并重叠部分。"""
    if not text or not terms:
        return []
    lower = text.lower()
    spans = []
    for term in terms:
        if not term:
            continue
        t = term.lower()
        start = 0
        while True:
            idx = lower.find(t, start)
            if idx == -1:
                break
            spans.append((idx, idx + len(t)))
            start = idx + len(t)
    if not spans:
        return []
    spans.sort()
    merged = [spans[0]]
    for s, e in spans[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _draw_highlighted_text(painter, rect, flags, text, font, default_color, terms):
    colors = current_theme_colors()
    metrics = QFontMetrics(font)
    elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width())
    spans = _find_highlight_spans(elided, terms)
    painter.setFont(font)
    if not spans:
        painter.setPen(QColor(default_color))
        painter.drawText(rect, flags, elided)
        return

    x = rect.left()
    cursor = 0
    for start, end in spans:
        if start > cursor:
            segment = elided[cursor:start]
            w = metrics.horizontalAdvance(segment)
            painter.setPen(QColor(default_color))
            painter.drawText(QRect(x, rect.top(), max(0, rect.right() - x + 1), rect.height()), flags, segment)
            x += w
        match_seg = elided[start:end]
        mw = metrics.horizontalAdvance(match_seg)
        bg_rect = QRect(x, rect.top() + 1, min(mw, max(0, rect.right() - x + 1)), max(1, rect.height() - 2))
        painter.fillRect(bg_rect, QColor(colors['HIGHLIGHT_BG']))
        painter.setPen(QColor(colors['HIGHLIGHT_FG']))
        painter.drawText(QRect(x, rect.top(), max(0, rect.right() - x + 1), rect.height()), flags, match_seg)
        x += mw
        cursor = end
    if cursor < len(elided):
        tail = elided[cursor:]
        painter.setPen(QColor(default_color))
        painter.drawText(QRect(x, rect.top(), max(0, rect.right() - x + 1), rect.height()), flags, tail)


class EntryDelegate(QStyledItemDelegate):
    """正文/标题占首行，搜索来源、标签与统计占次行，支持左侧色条、置顶标识与关键词高亮。"""

    PREVIEW = Qt.ItemDataRole.UserRole + 3
    DETAILS = Qt.ItemDataRole.UserRole + 4
    COLOR = Qt.ItemDataRole.UserRole + 5
    PINNED = Qt.ItemDataRole.UserRole + 6
    USE_COUNT = Qt.ItemDataRole.UserRole + 7
    HIGHLIGHT_TERMS = Qt.ItemDataRole.UserRole + 8
    INDEX_PREFIX = Qt.ItemDataRole.UserRole + 9

    def __init__(self, parent, *, numbered=False):
        super().__init__(parent)
        self.numbered = numbered

    def sizeHint(self, option, index):
        lines = 2 if index.data(self.DETAILS) else 1
        return QSize(super().sizeHint(option, index).width(), option.fontMetrics.height() * lines + 10)

    def paint(self, painter, option, index):
        style_option = QStyleOptionViewItem(option)
        self.initStyleOption(style_option, index)
        style_option.text = ''
        option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, style_option, painter, option.widget)
        painter.save()
        colors = current_theme_colors()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        color_hex = index.data(self.COLOR) or ''
        if color_hex and QColor.isValidColorName(color_hex):
            bar_rect = QRect(option.rect.left() + 2, option.rect.top() + 3, 3, max(6, option.rect.height() - 6))
            painter.fillRect(bar_rect, QColor(color_hex))

        area = option.rect.adjusted(10, 4, -8, -4)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        details = index.data(self.DETAILS)
        terms = index.data(self.HIGHLIGHT_TERMS) or []
        line = QRect(area)
        if details:
            line.setHeight(option.fontMetrics.height())

        prefix = index.data(self.INDEX_PREFIX) or ''
        if self.numbered:
            pw = max(option.fontMetrics.horizontalAdvance(f"{n}. ") for n in range(1, 10))
            painter.setFont(option.font)
            painter.setPen(QColor(colors['MUTED']))
            painter.drawText(QRect(line.left(), line.top(), pw, line.height()), flags, prefix)
            line.setLeft(line.left() + pw)

        preview = index.data(self.PREVIEW) or ''
        if index.data(self.PINNED):
            pin_width = option.fontMetrics.horizontalAdvance(' ★')
            pin_rect = QRect(line.right() - pin_width + 1, line.top(), pin_width, line.height())
            painter.setFont(option.font)
            painter.setPen(QColor(colors['ACCENT']))
            painter.drawText(pin_rect, flags, ' ★')
            line.setRight(pin_rect.left() - 1)
        _draw_highlighted_text(painter, line, flags, preview, option.font, colors['INK'], terms)

        if details:
            detail_rect = QRect(line.left(), line.bottom() + 1, area.right() - line.left() + 1, area.height() - line.height() - 1)
            font = painter.font()
            if font.pointSizeF() > 0:
                font.setPointSizeF(max(8, font.pointSizeF() - 1))
            _draw_highlighted_text(
                painter, detail_rect, flags, details, font,
                colors['ACCENT'] if selected else colors['MUTED'], terms,
            )
        painter.restore()
