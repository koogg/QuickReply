"""设置窗口和运行时配置变更。"""
from PyQt6.QtWidgets import QApplication
from utils import logger
from services.settings_service import changed_groups
from widgets.app_ui import toolbar_icon
from widgets.theme import apply_theme
from widgets.settings_dialog import SettingsDialog
from services.startup import configure_startup


class SettingsControllerMixin:
    def open_settings(self):
        while True:
            dialog = SettingsDialog(self.settings, self, parent_app=self)
            result = dialog.exec()
            values = dialog.get_settings() if result == SettingsDialog.DialogCode.Accepted else None
            dialog.deleteLater()
            if dialog.reload_requested:
                continue
            if values is not None:
                updated = {**self.settings, **values}
                updated.pop('dock_hotkey', None)
                if self._save_document(self.data, self.group_order, updated):
                    self.apply_settings(self.settings, updated)
            break

    def apply_settings(self, old_settings, updated):
        self.settings = updated
        changed = changed_groups(old_settings, updated)
        if 'hotkey' in changed:
            self._setup_hotkey()
        if 'dock' in changed:
            self._apply_float_search()
        if 'startup' in changed:
            self._apply_startup()
        if 'backup' in changed:
            self._apply_backup_schedule()
        if 'appearance' in changed:
            self._apply_appearance()

    def _apply_appearance(self):
        app = QApplication.instance()
        if app is not None:
            theme_name = self.settings.get('theme', 'light')
            font_size = self.settings.get('list_font_size')
            apply_theme(app, theme_name, font_size=font_size)
        for btn, icon_name in (
            (getattr(self, 'add_group_btn', None), 'group'),
            (getattr(self, 'add_entry_btn', None), 'entry'),
            (getattr(self, 'ai_btn', None), 'ai'),
            (getattr(self, 'settings_btn', None), 'settings'),
        ):
            if btn is not None:
                btn.setIcon(toolbar_icon(icon_name))
        for view in (getattr(self, 'quick_popup', None), getattr(self, 'floating_search', None)):
            if view is not None:
                view.refresh_theme_icons()

    def _apply_startup(self):
        try:
            configure_startup(self.settings.get('startup_enabled', False))
        except OSError as error:
            logger.error('开机启动设置失败: %s', error)
