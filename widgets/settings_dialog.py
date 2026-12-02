from PyQt6.QtCore import Qt, QSize, QTime
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QCheckBox,
    QDialogButtonBox, QWidget, QSpinBox, QGroupBox, QFormLayout,
    QPushButton, QTimeEdit, QLineEdit, QMessageBox, QScrollArea, QFrame,
    QPlainTextEdit, QTabWidget
)
from widgets.app_ui import toolbar_icon
from config import (
    BACKUP_KEEP_DEFAULT, BACKUP_KEEP_MAX, BACKUP_KEEP_MIN, BACKUP_TIME_DEFAULT,
    SETTINGS_DOCK_WIDTH_DEFAULT, SETTINGS_DOCK_WIDTH_MAX,
    SETTINGS_DOCK_WIDTH_MIN,
)
from services.ai_assistant import AI_PROMPT_TEMPLATES, DEFAULT_SYSTEM_PROMPT
from services.ai_credentials import CredentialError, LEGACY_KEY, read_api_key
from services.process_matcher import normalize_process_list
from widgets.hotkey_edit import HotkeyLineEdit


# ---- 设置项小工具 ----------------------------------------------------------

def _section(title):
    """构造一个带标题的分组容器。"""
    box = QGroupBox(title)
    inner = QVBoxLayout(box)
    inner.setSpacing(6)
    return box, inner


class BackupSection(QGroupBox):
    """备份设置区，独立成块方便复用。"""
    def __init__(self, settings):
        super().__init__('定时备份')
        row = QHBoxLayout(self)
        row.setSpacing(8)

        self.enabled_check = QCheckBox('启用每日定时备份')
        self.enabled_check.setChecked(settings.get('backup_enabled', False))
        row.addWidget(self.enabled_check)
        row.addSpacing(8)

        row.addWidget(QLabel('时间:'))
        self.time_edit = QTimeEdit()
        self.time_edit.setDisplayFormat('HH:mm')
        self.time_edit.setTime(QTime.fromString(
            settings.get('backup_time', BACKUP_TIME_DEFAULT), 'HH:mm'
        ))
        row.addWidget(self.time_edit)
        row.addSpacing(8)

        row.addWidget(QLabel('保留:'))
        self.keep_spin = QSpinBox()
        self.keep_spin.setRange(BACKUP_KEEP_MIN, BACKUP_KEEP_MAX)
        self.keep_spin.setValue(settings.get('backup_keep', BACKUP_KEEP_DEFAULT))
        self.keep_spin.setSuffix(' 份')
        row.addWidget(self.keep_spin)
        row.addStretch()

    def values(self):
        return {
            'backup_enabled': self.enabled_check.isChecked(),
            'backup_time': self.time_edit.time().toString('HH:mm'),
            'backup_keep': self.keep_spin.value(),
        }


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None, *, parent_app=None):
        super().__init__(parent)
        self.setWindowIcon(toolbar_icon('settings'))
        self.setWindowTitle('设置')
        self.setMinimumSize(560, 440)
        self.resize(670, 570)
        self.settings = settings.copy() if settings else {}
        self.parent_app = parent_app

        outer_layout = QVBoxLayout(self)
        outer_layout.setSpacing(8)
        tabs = QTabWidget(self)
        tabs.setIconSize(QSize(18, 18))
        outer_layout.addWidget(tabs, 1)

        def page(title, icon_name):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            container = QWidget()
            layout = QVBoxLayout(container)
            layout.setAlignment(Qt.AlignmentFlag.AlignTop)
            scroll.setWidget(container)
            tabs.addTab(scroll, toolbar_icon(icon_name), title)
            return layout

        general = page('快捷与通用', 'keyboard')
        dock = page('吸附', 'dock')
        ai = page('AI 辅助', 'ai')
        data = page('数据与备份', 'data')

        # ---- 触发方式 -----------------------------------------------------
        box, inner = _section('触发方式')
        trigger_row = QHBoxLayout()
        trigger_row.setSpacing(8)
        trigger_row.addWidget(QLabel('呼出方式:'))
        self.trigger_combo = QComboBox()
        self.trigger_combo.addItems(['鼠标中键', '自定义热键', '双击按键'])
        trigger_map = {'mouse': '鼠标中键', 'keyboard': '自定义热键', 'double_press': '双击按键'}
        raw = self.settings.get('trigger_type', 'double_press')
        self.trigger_combo.setCurrentText(trigger_map.get(raw, '双击按键'))
        self.trigger_combo.currentTextChanged.connect(self._on_trigger_type_changed)
        trigger_row.addWidget(self.trigger_combo)

        self.mouse_info = QLabel('点击鼠标中键呼出')
        self.mouse_info.setObjectName('helperText')
        trigger_row.addWidget(self.mouse_info)

        self.key_widget = QWidget()
        key_layout = QHBoxLayout(self.key_widget)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.addWidget(QLabel('热键:'))
        self.key_edit = HotkeyLineEdit()
        self.key_edit.setText(self.settings.get('trigger_key', ''))
        key_layout.addWidget(self.key_edit, 1)
        trigger_row.addWidget(self.key_widget, 1)

        self.double_key_widget = QWidget()
        dk_layout = QHBoxLayout(self.double_key_widget)
        dk_layout.setContentsMargins(0, 0, 0, 0)
        dk_layout.addWidget(QLabel('按键:'))
        self.double_key_combo = QComboBox()
        self.double_key_combo.addItems(['左Ctrl', '右Ctrl', '左Alt', '右Alt', '左Shift', '右Shift'])
        dk_map = {'<ctrl>': '左Ctrl', '<ctrl_r>': '右Ctrl', '<alt>': '左Alt',
                  '<alt_r>': '右Alt', '<shift>': '左Shift', '<shift_r>': '右Shift'}
        self.double_key_combo.setCurrentText(dk_map.get(self.settings.get('double_key', '<ctrl_r>'), '右Ctrl'))
        dk_layout.addWidget(self.double_key_combo)
        trigger_row.addWidget(self.double_key_widget)
        trigger_row.addStretch()
        inner.addLayout(trigger_row)
        general.addWidget(box)

        # ---- 吸附设置 -----------------------------------------------------
        box, inner = _section('吸附设置')
        dock_row1 = QHBoxLayout()
        dock_row1.setSpacing(8)
        self.dock_enabled_check = QCheckBox('启用吸附模式')
        self.dock_enabled_check.setChecked(self.settings.get('dock_enabled', False))
        dock_row1.addWidget(self.dock_enabled_check)
        dock_row1.addSpacing(8)
        dock_row1.addWidget(QLabel('位置:'))
        self.dock_pos_combo = QComboBox()
        self.dock_pos_combo.addItems(['底部', '右侧'])
        self.dock_pos_combo.setCurrentText(self.settings.get('dock_position', '底部'))
        self.dock_pos_combo.currentTextChanged.connect(self._on_dock_pos_changed)
        dock_row1.addWidget(self.dock_pos_combo)
        dock_row1.addSpacing(8)
        self.dock_width_label = QLabel('宽度:')
        dock_row1.addWidget(self.dock_width_label)
        self.dock_width_spin = QSpinBox()
        self.dock_width_spin.setRange(
            SETTINGS_DOCK_WIDTH_MIN, SETTINGS_DOCK_WIDTH_MAX
        )
        self.dock_width_spin.setValue(self.settings.get(
            'dock_width', SETTINGS_DOCK_WIDTH_DEFAULT
        ))
        self.dock_width_spin.setSuffix(' px')
        dock_row1.addWidget(self.dock_width_spin)
        dock_row1.addStretch()
        inner.addLayout(dock_row1)

        dock_row2 = QHBoxLayout()
        dock_row2.setSpacing(8)
        dock_row2.addWidget(QLabel('吸附快捷键:'))
        self.dock_key_edit = HotkeyLineEdit()
        self.dock_key_edit.setText(self.settings.get('dock_hotkey', ''))
        self.dock_key_edit.setPlaceholderText('可选')
        dock_row2.addWidget(self.dock_key_edit, 1)
        dock_row2.addSpacing(6)
        dock_row2.addWidget(QLabel('吸附目标:'))
        self.dock_filter_combo = QComboBox()
        self.dock_filter_combo.addItem('全部应用', 'all')
        self.dock_filter_combo.addItem('仅以下应用（白名单）', 'whitelist')
        self.dock_filter_combo.addItem('排除以下应用（黑名单）', 'blacklist')
        filter_idx = self.dock_filter_combo.findData(self.settings.get('dock_filter_mode', 'all'))
        self.dock_filter_combo.setCurrentIndex(max(0, filter_idx))
        self.dock_filter_combo.currentIndexChanged.connect(self._on_dock_filter_changed)
        dock_row2.addWidget(self.dock_filter_combo, 1)
        inner.addLayout(dock_row2)

        self.dock_processes_widget = QWidget()
        proc_layout = QHBoxLayout(self.dock_processes_widget)
        proc_layout.setContentsMargins(0, 0, 0, 0)
        proc_layout.addWidget(QLabel('进程名:'))
        self.dock_processes_edit = QLineEdit()
        self.dock_processes_edit.setPlaceholderText('例如 WeChat.exe, WXWork.exe, chrome.exe')
        self.dock_processes_edit.setText(', '.join(self.settings.get('dock_target_processes', [])))
        proc_layout.addWidget(self.dock_processes_edit, 1)
        preset_btn = QPushButton('常用预设')
        preset_btn.setToolTip('填入常见聊天与浏览器进程名')
        preset_btn.clicked.connect(self._fill_preset_processes)
        proc_layout.addWidget(preset_btn)
        inner.addWidget(self.dock_processes_widget)
        dock.addWidget(box)

        # ---- 通用 -----------------------------------------------------
        box, inner = _section('通用与外观')
        checks_row = QHBoxLayout()
        checks_row.setSpacing(12)
        self.search_check = QCheckBox('搜索窗跟随焦点')
        self.search_check.setChecked(self.settings.get('floating_search_enabled', True))
        checks_row.addWidget(self.search_check)

        self.startup_check = QCheckBox('开机自启')
        self.startup_check.setChecked(self.settings.get('startup_enabled', False))
        checks_row.addWidget(self.startup_check)

        self.restore_clipboard_check = QCheckBox('发送后恢复剪贴板')
        self.restore_clipboard_check.setChecked(
            self.settings.get('restore_clipboard_after_paste', False)
        )
        checks_row.addWidget(self.restore_clipboard_check)
        checks_row.addStretch()
        inner.addLayout(checks_row)

        general_row2 = QHBoxLayout()
        general_row2.setSpacing(8)
        general_row2.addWidget(QLabel('发送方式:'))
        self.send_mode_combo = QComboBox()
        self.send_mode_combo.addItem('仅粘贴（手动回车发送）', 'paste_only')
        self.send_mode_combo.addItem('粘贴并自动回车直发', 'paste_and_enter')
        sm_idx = self.send_mode_combo.findData(self.settings.get('send_mode', 'paste_only'))
        self.send_mode_combo.setCurrentIndex(max(0, sm_idx))
        general_row2.addWidget(self.send_mode_combo, 1)
        general_row2.addSpacing(6)
        general_row2.addWidget(QLabel('主题:'))
        self.theme_combo = QComboBox()
        self.theme_combo.addItem('浅色', 'light')
        self.theme_combo.addItem('深色', 'dark')
        theme_idx = self.theme_combo.findData(self.settings.get('theme', 'light'))
        self.theme_combo.setCurrentIndex(max(0, theme_idx))
        general_row2.addWidget(self.theme_combo)
        general_row2.addSpacing(6)
        general_row2.addWidget(QLabel('字号:'))
        self.font_size_spin = QSpinBox()
        self.font_size_spin.setRange(9, 16)
        self.font_size_spin.setValue(int(self.settings.get('list_font_size', 9) or 9))
        self.font_size_spin.setSuffix(' pt')
        general_row2.addWidget(self.font_size_spin)
        inner.addLayout(general_row2)
        general.addWidget(box)

        # ---- AI 辅助（自带模型） -----------------------------------------
        ai_box, ai_inner = _section('AI 辅助回复（自带模型，可选）')
        self.ai_enabled_check = QCheckBox('启用 AI 辅助回复（本地先召回话术 + 自带 OpenAI 兼容模型）')
        self.ai_enabled_check.setChecked(self.settings.get('ai_enabled', False))
        self.ai_enabled_check.toggled.connect(self._on_ai_enabled_changed)
        ai_inner.addWidget(self.ai_enabled_check)

        self.ai_fields_widget = QWidget()
        ai_layout = QVBoxLayout(self.ai_fields_widget)
        ai_layout.setContentsMargins(0, 0, 0, 0)
        ai_layout.setSpacing(6)

        ai_row1 = QHBoxLayout()
        ai_row1.setSpacing(6)
        ai_row1.addWidget(QLabel('Base URL:'))
        self.ai_base_url_edit = QLineEdit()
        self.ai_base_url_edit.setPlaceholderText('https://api.deepseek.com/v1')
        self.ai_base_url_edit.setText(self.settings.get('ai_base_url', ''))
        ai_row1.addWidget(self.ai_base_url_edit, 2)
        ai_row1.addWidget(QLabel('模型:'))
        self.ai_model_edit = QLineEdit()
        self.ai_model_edit.setPlaceholderText('deepseek-chat')
        self.ai_model_edit.setText(self.settings.get('ai_model', ''))
        ai_row1.addWidget(self.ai_model_edit, 1)
        ai_layout.addLayout(ai_row1)

        ai_row2 = QHBoxLayout()
        ai_row2.setSpacing(6)
        ai_row2.addWidget(QLabel('API Key:'))
        self.ai_key_edit = QLineEdit()
        self.ai_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_key_edit.setPlaceholderText('由当前 Windows 用户加密保存')
        try:
            self.ai_key_edit.setText(read_api_key(self.settings))
        except CredentialError as error:
            self.ai_key_edit.setPlaceholderText('旧密钥无法解密，请重新填写')
            self.ai_key_edit.setToolTip(str(error))
        self._initial_api_key = self.ai_key_edit.text()
        ai_row2.addWidget(self.ai_key_edit, 2)
        ai_layout.addLayout(ai_row2)
        options_row = QHBoxLayout()
        options_row.addWidget(QLabel('参考话术:'))
        self.ai_top_k_spin = QSpinBox()
        self.ai_top_k_spin.setRange(1, 15)
        self.ai_top_k_spin.setValue(int(self.settings.get('ai_top_k', 5) or 5))
        self.ai_top_k_spin.setSuffix(' 条')
        options_row.addWidget(self.ai_top_k_spin)
        options_row.addWidget(QLabel('模板:'))
        self.ai_template_combo = QComboBox()
        for name, tpl in AI_PROMPT_TEMPLATES:
            self.ai_template_combo.addItem(name, tpl)
        self.ai_template_combo.addItem('自定义提示词', '__custom__')
        current_prompt = (self.settings.get('ai_system_prompt') or '').strip() or DEFAULT_SYSTEM_PROMPT
        tpl_idx = self.ai_template_combo.findData(current_prompt)
        if tpl_idx >= 0:
            self.ai_template_combo.setCurrentIndex(tpl_idx)
        else:
            self.ai_template_combo.setCurrentIndex(self.ai_template_combo.count() - 1)
        self.ai_template_combo.currentIndexChanged.connect(self._on_ai_template_changed)
        options_row.addWidget(self.ai_template_combo, 1)
        ai_layout.addLayout(options_row)

        ai_row3 = QHBoxLayout()
        ai_row3.setSpacing(6)
        ai_row3.addWidget(QLabel('默认提示词:'))
        self.ai_prompt_edit = QPlainTextEdit()
        self.ai_prompt_edit.setMinimumHeight(self.fontMetrics().lineSpacing() * 5)
        self.ai_prompt_edit.setPlaceholderText('定义 AI 客服的角色、语气、字数与边界要求')
        self.ai_prompt_edit.setPlainText(current_prompt)
        self.ai_prompt_edit.textChanged.connect(self._on_ai_prompt_edited)
        ai_row3.addWidget(self.ai_prompt_edit, 1)
        ai_layout.addLayout(ai_row3)

        ai_inner.addWidget(self.ai_fields_widget)
        ai.addWidget(ai_box)

        # ---- 定时备份 -----------------------------------------------------
        self.backup_section = BackupSection(self.settings)
        data.addWidget(self.backup_section)

        data_actions = QHBoxLayout()
        manage = QPushButton('打开数据管理…')
        manage.clicked.connect(self._open_data_management)
        data_actions.addWidget(manage)
        stats_btn = QPushButton('本机使用统计…')
        stats_btn.clicked.connect(self._open_usage_stats)
        data_actions.addWidget(stats_btn)
        data_actions.addStretch()
        data.addLayout(data_actions)

        bottom_row = QHBoxLayout()
        bottom_row.addStretch()

        button_box = QDialogButtonBox()
        button_box.addButton('确定', QDialogButtonBox.ButtonRole.AcceptRole)
        button_box.addButton('取消', QDialogButtonBox.ButtonRole.RejectRole)
        button_box.accepted.connect(self._on_accept)
        button_box.rejected.connect(self.reject)
        bottom_row.addWidget(button_box)
        outer_layout.addLayout(bottom_row)

        self._on_trigger_type_changed(self.trigger_combo.currentText())
        self._on_dock_pos_changed(self.dock_pos_combo.currentText())
        self._on_dock_filter_changed()
        self._on_ai_enabled_changed(self.ai_enabled_check.isChecked())

    def _on_ai_enabled_changed(self, enabled):
        self.ai_fields_widget.setVisible(bool(enabled))

    def _on_ai_template_changed(self):
        data = self.ai_template_combo.currentData()
        if data and data != '__custom__':
            self.ai_prompt_edit.blockSignals(True)
            self.ai_prompt_edit.setPlainText(data)
            self.ai_prompt_edit.blockSignals(False)

    def _on_ai_prompt_edited(self):
        text = self.ai_prompt_edit.toPlainText().strip()
        idx = self.ai_template_combo.findData(text)
        self.ai_template_combo.blockSignals(True)
        if idx >= 0:
            self.ai_template_combo.setCurrentIndex(idx)
        else:
            self.ai_template_combo.setCurrentIndex(self.ai_template_combo.count() - 1)
        self.ai_template_combo.blockSignals(False)

    def _open_usage_stats(self):
        if self.parent_app is not None and hasattr(self.parent_app, 'open_usage_stats_dialog'):
            self.parent_app.open_usage_stats_dialog(self)

    def _open_data_management(self):
        if self.parent_app is None:
            return
        dialog = QDialog(self)
        dialog.setWindowIcon(toolbar_icon('data'))
        dialog.setWindowTitle('数据管理')
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel('JSON 导出仅包含话术和设置；需要连同图片和附件迁移请使用 ZIP 完整备份包。'))
        for title, callback in (
            ('导出话术 JSON…', self.parent_app.export_data),
            ('导入话术 JSON…', self.parent_app.import_data),
            ('导出完整 ZIP 备份包（含附件）…', self.parent_app.export_zip_data),
            ('导入完整 ZIP 备份包（含附件）…', self.parent_app.import_zip_data),
            ('从历史备份恢复…', lambda: self.parent_app.open_backup_restore_dialog(dialog)),
            ('清理未引用附件…', self.parent_app._clean_unused_files),
            ('管理媒体回收区…', lambda: self.parent_app.open_trash_dialog(dialog)),
        ):
            button = QPushButton(title)
            button.clicked.connect(callback)
            layout.addWidget(button)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.exec()
        dialog.deleteLater()

    # ---- 视图联动 -----------------------------------------------------

    def _on_accept(self):
        new_settings = self.get_settings()
        trigger_hk = (
            new_settings['trigger_key'].strip().lower()
            if new_settings.get('trigger_type') == 'keyboard' else ''
        )
        dock_hk = new_settings.get('dock_hotkey', '').strip().lower()
        if trigger_hk and dock_hk and trigger_hk == dock_hk:
            QMessageBox.warning(self, '热键冲突', '全局呼出热键与吸附快捷键不能相同。')
            return
        self.accept()

    def _on_dock_pos_changed(self, pos):
        show_width = (pos == '右侧')
        self.dock_width_label.setVisible(show_width)
        self.dock_width_spin.setVisible(show_width)

    def _on_dock_filter_changed(self):
        mode = self.dock_filter_combo.currentData()
        self.dock_processes_widget.setVisible(mode != 'all')

    def _fill_preset_processes(self):
        presets = [
            'WeChat.exe', 'WXWork.exe', 'QQ.exe', 'AliWorkbench.exe',
            'DingTalk.exe', 'chrome.exe', 'msedge.exe',
        ]
        existing = normalize_process_list(self.dock_processes_edit.text())
        merged = existing[:]
        for name in presets:
            if name.lower() not in merged:
                merged.append(name)
        self.dock_processes_edit.setText(', '.join(merged))

    def _on_trigger_type_changed(self, trigger_type):
        self.key_widget.setVisible(trigger_type == '自定义热键')
        self.double_key_widget.setVisible(trigger_type == '双击按键')
        self.mouse_info.setVisible(trigger_type == '鼠标中键')

    def get_settings(self):
        dk_map = {'左Ctrl': '<ctrl>', '右Ctrl': '<ctrl_r>', '左Alt': '<alt>',
                  '右Alt': '<alt_r>', '左Shift': '<shift>', '右Shift': '<shift_r>'}
        trigger_map = {'鼠标中键': 'mouse', '自定义热键': 'keyboard', '双击按键': 'double_press'}
        result = {
            'trigger_type': trigger_map[self.trigger_combo.currentText()],
            'trigger_key': self.key_edit.text().strip(),
            'double_key': dk_map[self.double_key_combo.currentText()],
            'floating_search_enabled': self.search_check.isChecked(),
            'startup_enabled': self.startup_check.isChecked(),
            'dock_hotkey': self.dock_key_edit.text().strip(),
            'dock_position': self.dock_pos_combo.currentText(),
            'dock_width': self.dock_width_spin.value(),
            'dock_enabled': self.dock_enabled_check.isChecked(),
            'dock_filter_mode': self.dock_filter_combo.currentData() or 'all',
            'dock_target_processes': normalize_process_list(self.dock_processes_edit.text()),
            'send_mode': self.send_mode_combo.currentData() or 'paste_only',
            'restore_clipboard_after_paste': self.restore_clipboard_check.isChecked(),
            'theme': self.theme_combo.currentData() or 'light',
            'list_font_size': self.font_size_spin.value(),
            'ai_enabled': self.ai_enabled_check.isChecked(),
            'ai_base_url': self.ai_base_url_edit.text().strip(),
            'ai_model': self.ai_model_edit.text().strip(),
            'ai_top_k': self.ai_top_k_spin.value(),
            'ai_system_prompt': self.ai_prompt_edit.toPlainText().strip() or DEFAULT_SYSTEM_PROMPT,
        }
        if self.ai_key_edit.text() != self._initial_api_key:
            result[LEGACY_KEY] = self.ai_key_edit.text().strip()
        result.update(self.backup_section.values())
        return result
