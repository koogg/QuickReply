"""吸附面板的多屏坐标转换、尺寸限制与布局。"""
from PyQt6.QtCore import QPoint, QRect, QSize
from config import (
    SETTINGS_DOCK_HEIGHT_DEFAULT, SETTINGS_DOCK_HEIGHT_MIN, SETTINGS_DOCK_HEIGHT_MAX,
    SETTINGS_DOCK_WIDTH_DEFAULT, SETTINGS_DOCK_WIDTH_MAX, SETTINGS_DOCK_WIDTH_MIN,
)


def logical_rect(rect, origin, logical_origin, scale):
    """只缩放相对显示器原点的距离，保留负坐标副屏的位置。"""
    if scale <= 0:
        raise ValueError('显示器缩放比例必须为正数')
    return QRect(
        logical_origin.x() + round((rect.left - origin[0]) / scale),
        logical_origin.y() + round((rect.top - origin[1]) / scale),
        round((rect.right - rect.left) / scale),
        round((rect.bottom - rect.top) / scale),
    )


def resized_rect(original, bounds, horizontal, bottom, delta):
    width, height = original.width(), original.height()
    if horizontal:
        max_width = SETTINGS_DOCK_WIDTH_MAX
        if bounds:
            room = (original.right() - bounds.left() + 1 if horizontal < 0
                    else bounds.right() - original.left() + 1)
            max_width = min(max_width, max(1, room))
        width = min(max_width, max(SETTINGS_DOCK_WIDTH_MIN, width + horizontal * delta.x()))
    if bottom:
        max_height = SETTINGS_DOCK_HEIGHT_MAX
        if bounds:
            max_height = min(max_height, max(1, bounds.bottom() - original.top() + 1))
        height = min(max_height, max(SETTINGS_DOCK_HEIGHT_MIN, height + delta.y()))
    x = original.right() + 1 - width if horizontal < 0 else original.left()
    return QRect(x, original.top(), width, height)


class DockGeometryMixin:
    def _apply_right_size(self, *, target_height=None, screen_area=None):
        settings = self.parent_app.settings if self.parent_app else {}
        width = settings.get('dock_width', SETTINGS_DOCK_WIDTH_DEFAULT)
        height = settings.get('dock_height')
        if type(width) is not int:
            width = SETTINGS_DOCK_WIDTH_DEFAULT
        if type(height) is not int or height <= 0:
            height = target_height if target_height is not None else SETTINGS_DOCK_HEIGHT_DEFAULT
        width = min(SETTINGS_DOCK_WIDTH_MAX, max(SETTINGS_DOCK_WIDTH_MIN, width))
        height = min(SETTINGS_DOCK_HEIGHT_MAX, max(SETTINGS_DOCK_HEIGHT_MIN, height))
        if screen_area is None and self.screen():
            screen_area = self.screen().availableGeometry()
        if screen_area is not None:
            width = min(width, screen_area.width())
            height = min(height, screen_area.height())
        size = QSize(width, height)
        if size != self.size() or size != self.minimumSize() or size != self.maximumSize():
            self.setFixedSize(size)

    def _place_dock(self, frame, work_area):
        if self._orientation == '右侧':
            self._apply_right_size(target_height=frame.height() - 20, screen_area=work_area)
            w_size, h_size = self.width(), self.height()
            x = frame.x() + frame.width() + 2
            y = frame.top() + 5
        elif frame.width() > 100:
            w_size = min(frame.width(), work_area.width())
            if self.minimumWidth() != w_size or self.maximumWidth() != w_size:
                self.setFixedWidth(w_size)
            h_size = self.height() or self.sizeHint().height()
            x = frame.left()
            y = frame.bottom() + 1
        else:
            return

        # 把 widget 约束在该屏的可用工作区（避开任务栏等）。
        x = max(work_area.left(), min(x, work_area.right() + 1 - w_size))
        y = max(work_area.top(), min(y, work_area.bottom() + 1 - h_size))
        if self.pos() != QPoint(x, y):
            self.move(x, y)
