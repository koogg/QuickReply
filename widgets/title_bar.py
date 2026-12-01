from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QFont, QMouseEvent
from PyQt6.QtWidgets import QWidget, QHBoxLayout, QLabel, QPushButton


class CustomTitleBar(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent_window = parent
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(36)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 4, 0)
        layout.setSpacing(0)

        self.icon_label = QLabel()
        self.icon_label.setPixmap(parent.windowIcon().pixmap(QSize(20, 20), self.devicePixelRatioF()))
        self.icon_label.setFixedWidth(28)
        layout.addWidget(self.icon_label)

        self.title_label = QLabel(parent.windowTitle())
        parent.windowTitleChanged.connect(self.title_label.setText)
        self.title_label.setFont(QFont('Microsoft YaHei UI', 11, QFont.Weight.Bold))
        layout.addWidget(self.title_label)
        layout.addStretch()

        min_btn = QPushButton('─')
        min_btn.setFixedSize(32, 28)
        min_btn.setAccessibleName('最小化')
        min_btn.setToolTip('最小化')
        min_btn.clicked.connect(parent.showMinimized)
        layout.addWidget(min_btn)

        close_btn = QPushButton('✕')
        close_btn.setFixedSize(32, 28)
        close_btn.setAccessibleName('隐藏到托盘')
        close_btn.setToolTip('隐藏到托盘')
        close_btn.clicked.connect(parent.close)
        layout.addWidget(close_btn)

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.parent_window.windowHandle()
            if handle:
                handle.startSystemMove()
            event.accept()
