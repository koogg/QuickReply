from html import escape

from PyQt6.QtCore import Qt, QSize, QRect
from PyQt6.QtGui import QColor, QFont, QFontMetrics

from widgets.theme import current_theme_colors
from PyQt6.QtWidgets import QListWidgetItem, QStyle, QStyledItemDelegate, QStyleOptionViewItem
from utils import get_entry_preview, make_entry_label, search_match_excerpt


def make_entry_list_item(match, terms, preview_length, *, group_role, show_group,
                         row=None, show_usage=False, tag_badges=False):
    group, index, entry, plain = match
    preview = get_entry_preview(entry, preview_length, plain=plain)
    tags = entry.get('tags', [])
    item = QListWidgetItem(make_entry_label(preview, group, tags, show_group=show_group))
    details = [group] if show_group else []
    if tag_badges and tags:
        item.setData(EntryDelegate.TAGS, tags)
    else:
        details.extend(f'#{tag}' for tag in tags)
    if show_usage:
        count = int(entry.get('use_count', 0) or 0)
        if count > 0:
            details.append(f'已用{count}次')
    excerpt = search_match_excerpt(plain, preview, terms)
    if excerpt:
        details.insert(0, excerpt)
    item.setData(Qt.ItemDataRole.UserRole, index)
    item.setData(group_role, group)
    item.setData(EntryDelegate.PREVIEW, preview)
    item.setData(EntryDelegate.DETAILS, '  '.join(details))
    item.setData(EntryDelegate.COLOR, entry.get('color', ''))
    item.setData(EntryDelegate.PINNED, bool(entry.get('pinned', False)))
    item.setData(EntryDelegate.HIGHLIGHT_TERMS, terms)
    if row is not None and row < 9:
        item.setData(EntryDelegate.INDEX_PREFIX, f'{row + 1}. ')
    if tag_badges and tags:
        item.setToolTip(escape('、'.join(tags)) + '<br>' + escape(plain or preview))
    else:
        item.setToolTip(entry.get('html_content', ''))
    return item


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
    HIGHLIGHT_TERMS = Qt.ItemDataRole.UserRole + 8
    INDEX_PREFIX = Qt.ItemDataRole.UserRole + 9
    TAGS = Qt.ItemDataRole.UserRole + 10

    @staticmethod
    def _draw_tag_badges(painter, line, font, tags, color, colors, terms):
        badge_color = QColor(color)
        if badge_color.isValid():
            channels = [badge_color.redF(), badge_color.greenF(), badge_color.blueF()]
            linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
                      for c in channels]
            luminance = sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
            ink = QColor('#000000' if luminance > 0.179 else '#ffffff')
        else:
            badge_color = QColor(colors['SELECTED'])
            ink = QColor(colors['INK'])
        metrics = QFontMetrics(font)
        tag_font = QFont(font)
        available = line.width() // 2
        for tag in tags:
            if available < 18:
                break
            text = metrics.elidedText(tag, Qt.TextElideMode.ElideRight, available - 10)
            width = metrics.horizontalAdvance(text) + 8
            rect = QRect(line.left(), line.top(), width, line.height())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(badge_color)
            painter.drawRoundedRect(rect, 3, 3)
            tag_font.setUnderline(bool(_find_highlight_spans(tag, terms)))
            painter.setFont(tag_font)
            painter.setPen(ink)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
            available -= width + 4
            line.setLeft(line.left() + width + 4)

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
        detail_left = line.left()
        tags = index.data(self.TAGS)
        if tags:
            self._draw_tag_badges(painter, line, option.font, tags, color_hex, colors, terms)
        _draw_highlighted_text(painter, line, flags, preview, option.font, colors['INK'], terms)

        if details:
            detail_rect = QRect(detail_left, line.bottom() + 1, area.right() - detail_left + 1, area.height() - line.height() - 1)
            font = painter.font()
            if font.pointSizeF() > 0:
                font.setPointSizeF(max(8, font.pointSizeF() - 1))
            _draw_highlighted_text(
                painter, detail_rect, flags, details, font,
                colors['ACCENT'] if selected else colors['MUTED'], terms,
            )
        painter.restore()
