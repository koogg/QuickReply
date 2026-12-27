from html import escape

from PyQt6.QtCore import Qt, QSize, QRect, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter

from widgets.theme import current_theme_colors
from PyQt6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QStyleOptionViewItem
from services.search_service import get_entry_preview, make_entry_label, search_match_excerpt, truncate_preview


def make_entry_list_item(match, terms, preview_length, *, group_role, show_group,
                         row=None, show_usage=False, tag_badges=False):
    group, index, entry, plain = match
    preview = get_entry_preview(entry, preview_length, plain=plain)
    tags = entry.get('tags', [])
    item = QListWidgetItem(make_entry_label(preview, group, tags, show_group=show_group))
    details = [group] if show_group else []
    color = entry.get('color', '')
    title = entry.get('title', '').strip()
    marked = color and QColor.isValidColorName(color) and (tags or title)
    visible_preview = preview
    if marked:
        label = next((tag for tag in tags if _find_highlight_spans(tag, terms)), tags[0]) if tags else title
        suffix = f' +{len(tags) - 1}' if len(tags) > 1 else ''
        body = plain if preview_length is None else truncate_preview(plain, preview_length)
        item.setData(EntryDelegate.MARK_LABEL, (label, suffix))
        item.setData(EntryDelegate.BODY_PREVIEW, body)
        visible_preview = f'{label} {body}'
        if tags and title:
            details.insert(0, preview)
            visible_preview += f' {preview}'
    excerpt = search_match_excerpt(plain, visible_preview, terms)
    if not marked:
        if tag_badges and tags and not excerpt:
            item.setData(EntryDelegate.TAGS, tags)
        elif not tag_badges:
            details.extend(f'#{tag}' for tag in tags)
    if show_usage:
        count = int(entry.get('use_count', 0) or 0)
        if count > 0:
            details.append(f'已用{count}次')
    if excerpt:
        details.insert(0, excerpt)
    item.setData(Qt.ItemDataRole.UserRole, index)
    item.setData(group_role, group)
    item.setData(EntryDelegate.PREVIEW, preview)
    item.setData(EntryDelegate.DETAILS, '  '.join(details))
    item.setData(EntryDelegate.COLOR, color)
    item.setData(EntryDelegate.PINNED, bool(entry.get('pinned', False)))
    item.setData(EntryDelegate.HIGHLIGHT_TERMS, terms)
    if row is not None and row < 9:
        item.setData(EntryDelegate.INDEX_PREFIX, f'{row + 1}. ')
    if (tag_badges or marked) and tags:
        item.setToolTip('<br>'.join(escape(part) for part in (title, '、'.join(tags), plain) if part))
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
    """绘制话术预览、标记色标签、辅助信息、置顶标识与关键词高亮。"""

    PREVIEW = Qt.ItemDataRole.UserRole + 3
    DETAILS = Qt.ItemDataRole.UserRole + 4
    COLOR = Qt.ItemDataRole.UserRole + 5
    PINNED = Qt.ItemDataRole.UserRole + 6
    HIGHLIGHT_TERMS = Qt.ItemDataRole.UserRole + 8
    INDEX_PREFIX = Qt.ItemDataRole.UserRole + 9
    TAGS = Qt.ItemDataRole.UserRole + 10
    MARK_LABEL = Qt.ItemDataRole.UserRole + 11
    BODY_PREVIEW = Qt.ItemDataRole.UserRole + 12

    @staticmethod
    def _mark_badge_geometry(line, metrics, label, suffix, has_body):
        available = line.width() // 2 if has_body else line.width()
        room = available - metrics.horizontalAdvance(suffix) - 12
        if room < metrics.horizontalAdvance('…'):
            return QRect(), ''
        text = metrics.elidedText(label, Qt.TextElideMode.ElideRight, room)
        width = metrics.horizontalAdvance(text + suffix) + 12
        return QRect(line.left(), line.top(), width, line.height()), text

    @staticmethod
    def _draw_mark_badge(painter, badge, font, text, suffix, color, terms):
        channels = (color.redF(), color.greenF(), color.blueF())
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        luminance = sum(c * weight for c, weight in zip(linear, (0.2126, 0.7152, 0.0722)))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(badge, 5, 5)
        badge_font = QFont(font)
        badge_font.setUnderline(bool(_find_highlight_spans(text, terms)))
        painter.setFont(badge_font)
        painter.setPen(QColor('#000000' if luminance > 0.179 else '#ffffff'))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text + suffix)
        painter.restore()

    @staticmethod
    def _draw_tag_badge(painter, line, font, tags, colors, terms, has_details):
        metrics = QFontMetrics(font)
        available = line.width() // 2 if has_details else line.width()
        primary = next((tag for tag in tags if _find_highlight_spans(tag, terms)), tags[0])
        suffix = f' +{len(tags) - 1}' if len(tags) > 1 else ''
        room = available - metrics.horizontalAdvance(suffix) - 8
        if room < metrics.horizontalAdvance('…'):
            return
        text = metrics.elidedText(primary, Qt.TextElideMode.ElideRight, room) + suffix
        width = metrics.horizontalAdvance(text) + 8
        badge = QRect(line.left(), line.top(), width, line.height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(colors['TINT']))
        painter.drawRoundedRect(badge, 3, 3)
        painter.setPen(QColor(colors['INK']))
        painter.setFont(font)
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        line.setLeft(badge.right() + 5)

    def __init__(self, parent, *, numbered=False, trailing_width=0, fit_width=False):
        super().__init__(parent)
        self.numbered = numbered
        self.trailing_width = trailing_width
        self.fit_width = fit_width

    def sizeHint(self, option, index):
        lines = 2 if index.data(self.DETAILS) or index.data(self.TAGS) else 1
        width = 0 if self.fit_width else super().sizeHint(option, index).width()
        return QSize(width, option.fontMetrics.height() * lines + 10)

    def _first_line(self, area, metrics, index):
        line = QRect(area)
        if index.data(self.DETAILS) or index.data(self.TAGS):
            line.setHeight(metrics.height() + (2 if index.data(self.MARK_LABEL) else 0))
        prefix_rect, pin_rect = QRect(), QRect()
        if self.numbered:
            width = max(metrics.horizontalAdvance(f'{n}. ') for n in range(1, 10))
            prefix_rect = QRect(line.left(), line.top(), width, line.height())
            line.setLeft(line.left() + width)
        if index.data(self.PINNED):
            width = metrics.horizontalAdvance(' ★')
            pin_rect = QRect(line.right() - width + 1, line.top(), width, line.height())
            line.setRight(pin_rect.left() - 1)
        return line, prefix_rect, pin_rect

    def label_at(self, option, index, point):
        mark_label = index.data(self.MARK_LABEL)
        if not mark_label:
            return ''
        area = option.rect.adjusted(10, 4, -8 - self.trailing_width, -4)
        line, _, _ = self._first_line(area, option.fontMetrics, index)
        label, suffix = mark_label
        rect, _ = self._mark_badge_geometry(line, option.fontMetrics, label, suffix, bool(index.data(self.BODY_PREVIEW)))
        return label if rect.contains(point) else ''

    def paint(self, painter, option, index):
        style_option = QStyleOptionViewItem(option)
        self.initStyleOption(style_option, index)
        style_option.text = ''
        option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, style_option, painter, option.widget)
        painter.save()
        colors = current_theme_colors()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        color_hex = index.data(self.COLOR) or ''
        mark_label = index.data(self.MARK_LABEL)
        if not mark_label and color_hex and QColor.isValidColorName(color_hex):
            bar_rect = QRect(option.rect.left() + 2, option.rect.top() + 3, 3, max(6, option.rect.height() - 6))
            painter.fillRect(bar_rect, QColor(color_hex))

        area = option.rect.adjusted(10, 4, -8 - self.trailing_width, -4)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        details = index.data(self.DETAILS)
        terms = index.data(self.HIGHLIGHT_TERMS) or []
        line, prefix_rect, pin_rect = self._first_line(area, option.fontMetrics, index)
        tags = index.data(self.TAGS)

        prefix = index.data(self.INDEX_PREFIX) or ''
        if self.numbered:
            painter.setFont(option.font)
            painter.setPen(QColor(colors['MUTED']))
            painter.drawText(prefix_rect, flags, prefix)

        preview = index.data(self.PREVIEW) or ''
        if not pin_rect.isNull():
            painter.setFont(option.font)
            painter.setPen(QColor(colors['ACCENT']))
            painter.drawText(pin_rect, flags, ' ★')
        detail_left = line.left()
        if mark_label:
            label, suffix = mark_label
            body = index.data(self.BODY_PREVIEW) or ''
            badge, text = self._mark_badge_geometry(line, option.fontMetrics, label, suffix, bool(body))
            if not badge.isEmpty():
                self._draw_mark_badge(painter, badge, option.font, text, suffix, QColor(color_hex), terms)
                line.setLeft(badge.right() + 7)
                preview = body
        if line.width() > 0 and preview:
            _draw_highlighted_text(painter, line, flags, preview, option.font, colors['INK'], terms)

        if details or tags:
            detail_rect = QRect(detail_left, line.bottom() + 1, area.right() - detail_left + 1, area.height() - line.height() - 1)
            font = QFont(option.font)
            if font.pointSizeF() > 0:
                font.setPointSizeF(max(8, font.pointSizeF() - 1))
            if tags:
                self._draw_tag_badge(painter, detail_rect, font, tags, colors, terms, bool(details))
            _draw_highlighted_text(
                painter, detail_rect, flags, details, font,
                colors['ACCENT'] if selected else colors['MUTED'], terms,
            )
        painter.restore()


class EntryListWidget(QListWidget):
    """让标签点击与普通话术点击走不同操作。"""

    labelClicked = pyqtSignal(str)
    _pressed_label = ''

    def _label_at(self, point):
        index = self.indexAt(point)
        if not index.isValid():
            return ''
        option = QStyleOptionViewItem()
        self.initViewItemOption(option)
        option.rect = self.visualRect(index)
        return self.itemDelegate().label_at(option, index, point)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed_label = self._label_at(event.position().toPoint())
            if self._pressed_label:
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._label_at(event.position().toPoint()):
            self.mousePressEvent(event)
            return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._pressed_label:
            label, self._pressed_label = self._pressed_label, ''
            event.accept()
            if self._label_at(event.position().toPoint()) == label:
                self.labelClicked.emit(label)
            return
        super().mouseReleaseEvent(event)
