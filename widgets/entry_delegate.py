from PyQt6.QtCore import Qt, QSize, QRect
from PyQt6.QtGui import QColor, QFontMetrics

from widgets.theme import INK, MUTED, ACCENT
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem


class EntryDelegate(QStyledItemDelegate):
    """正文占首行，搜索来源和标签占次行，完整标签仍供辅助功能读取。"""

    PREVIEW = Qt.ItemDataRole.UserRole + 3
    DETAILS = Qt.ItemDataRole.UserRole + 4

    def sizeHint(self, option, index):
        lines = 2 if index.data(self.DETAILS) else 1
        return QSize(super().sizeHint(option, index).width(), option.fontMetrics.height() * lines + 10)

    def paint(self, painter, option, index):
        style_option = QStyleOptionViewItem(option)
        self.initStyleOption(style_option, index)
        style_option.text = ''
        option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, style_option, painter, option.widget)
        painter.save()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        area = option.rect.adjusted(8, 4, -8, -4)
        flags = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        details = index.data(self.DETAILS)
        line = QRect(area)
        if details:
            line.setHeight(option.fontMetrics.height())
        painter.setFont(option.font)
        painter.setPen(QColor(INK))
        painter.drawText(line, flags, option.fontMetrics.elidedText(
            index.data(self.PREVIEW) or '', Qt.TextElideMode.ElideRight, line.width()))
        if details:
            line.moveTop(line.bottom() + 1)
            font = painter.font()
            if font.pointSizeF() > 0:
                font.setPointSizeF(max(8, font.pointSizeF() - 1))
            painter.setFont(font)
            painter.setPen(QColor(ACCENT if selected else MUTED))
            painter.drawText(line, flags, QFontMetrics(font).elidedText(
                details, Qt.TextElideMode.ElideRight, line.width()))
        painter.restore()
