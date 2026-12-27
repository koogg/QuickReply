"""主窗口托盘菜单、显示切换及有序退出。"""
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox, QSystemTrayIcon, QMenu, QApplication
from PyQt6.QtGui import QAction
from config import APP_AUTHOR, APP_NAME, APP_WINDOW_TITLE
from services.ai_assistant import running_requests


class TrayControllerMixin:
    def _setup_tray(self):
        self.tray_icon = QSystemTrayIcon(self.windowIcon(), self)
        self.tray_icon.setToolTip(APP_WINDOW_TITLE)
        tray_menu = QMenu(self)
        self.window_toggle_action = tray_menu.addAction('显示窗口')
        self.window_toggle_action.triggered.connect(self._toggle_main_window)
        tray_menu.aboutToShow.connect(self._update_tray_window_action)
        self.dock_toggle_action = tray_menu.addAction('启用吸附')
        self.dock_toggle_action.triggered.connect(self._toggle_dock)
        about_action = QAction(f'关于{APP_NAME}', self)
        about_action.triggered.connect(self.show_about)
        tray_menu.addAction(about_action)
        tray_menu.addSeparator()
        quit_action = QAction('退出程序', self)
        quit_action.triggered.connect(self.quit_app)
        tray_menu.addAction(quit_action)
        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self.on_tray_activated)
        self.tray_icon.show()

    def show_about(self):
        QMessageBox.about(self, f'关于{APP_NAME}', f'{APP_WINDOW_TITLE}\n\n作者 {APP_AUTHOR}')

    def show_and_raise(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _main_window_is_shown(self):
        return self.isVisible() and not self.isMinimized()

    def _update_tray_window_action(self):
        self.window_toggle_action.setText('隐藏窗口' if self._main_window_is_shown() else '显示窗口')

    def _toggle_main_window(self):
        if self._main_window_is_shown():
            self.close()
        else:
            self.show_and_raise()

    def on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_and_raise()

    def quit_app(self):
        app = QApplication.instance()
        if app.property('quickreply_exiting'):
            return
        if getattr(self, '_archive_busy', False):
            QMessageBox.information(self, '数据管理', '请等待备份操作完成再退出。')
            return
        if not self._flush_usage():
            if QMessageBox.question(
                self, '保存统计失败', '最近的使用统计可能丢失，仍然退出吗？',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
            self._usage_dirty = False
            self._usage_timer.stop()
        app.setProperty('quickreply_exiting', True)
        workers = running_requests(app)
        if workers:
            self.tray_icon.showMessage('正在退出', '正在等待 AI 请求结束，回复将被忽略。')
            for worker in workers:
                worker.requestInterruption()
            self.stop_background_tasks()
            self._wait_for_requests()
        else:
            QApplication.quit()

    def _wait_for_requests(self):
        if running_requests(QApplication.instance()):
            QTimer.singleShot(100, self._wait_for_requests)
        else:
            QApplication.quit()
