from PyQt6.QtCore import Qt, QSize, QTime
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QCheckBox,
    QDialogButtonBox, QWidget, QSpinBox, QGroupBox,
    QPushButton, QTimeEdit, QLineEdit, QScrollArea, QFrame,
    QPlainTextEdit, QTabWidget, QFormLayout, QListWidget
)
from widgets.app_ui import toolbar_icon
from config import (
    AI_BASE_URL_DEFAULT, AI_MODEL_DEFAULT, SETTINGS_DOCK_POSITION_DEFAULT,
    BACKUP_KEEP_DEFAULT, BACKUP_KEEP_MAX, BACKUP_KEEP_MIN, BACKUP_TIME_DEFAULT,
    SETTINGS_DOCK_WIDTH_DEFAULT, SETTINGS_DOCK_WIDTH_MAX,
    SETTINGS_DOCK_WIDTH_MIN,
)
from services.ai_assistant import AI_PROMPT_TEMPLATES, DEFAULT_SYSTEM_PROMPT, resolve_system_prompt
from services.ai_credentials import CredentialError, LEGACY_KEY, read_api_key
from services.process_matcher import dock_targets, normalize_process_list
from widgets.dock_apps import choose_open_app
from widgets.hotkey_edit import HotkeyLineEdit
from widgets.theme import THEMES, THEME_LABELS

# ---- 设置项小工具 ----------------------------------------------------------

def _form(parent=None):
    form = QFormLayout(parent)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    form.setHorizontalSpacing(16)
    form.setVerticalSpacing(10)
    return form


def _section(title):
    box = QGroupBox(title)
    return box, _form(box)


def _theme_swatch(colors):
    swatch = QPixmap(29, 14)
    swatch.fill(QColor(colors['BORDER']))
    with QPainter(swatch) as painter:
        for index, role in enumerate(('SURFACE', 'SELECTED', 'ACCENT')):
            painter.fillRect(1 + index * 9, 1, 9, 12, QColor(colors[role]))
    return QIcon(swatch)


class BackupSection(QGroupBox):
    """备份设置区，独立成块方便复用。"""
    def __init__(self, settings):
        super().__init__('定时备份')
        form = _form(self)

        self.enabled_check = QCheckBox('启用每日定时备份')
        self.enabled_check.setChecked(settings.get('backup_enabled', False))
        form.addRow(self.enabled_check)

        self.time_edit = QTimeEdit()
        self.time_edit.setDisplayFormat('HH:mm')
        self.time_edit.setTime(QTime.fromString(
            settings.get('backup_time', BACKUP_TIME_DEFAULT), 'HH:mm'
        ))
        form.addRow('备份时间', self.time_edit)

        self.keep_spin = QSpinBox()
        self.keep_spin.setRange(BACKUP_KEEP_MIN, BACKUP_KEEP_MAX)
        self.keep_spin.setValue(settings.get('backup_keep', BACKUP_KEEP_DEFAULT))
        self.keep_spin.setSuffix(' 份')
        form.addRow('保留份数', self.keep_spin)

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
            layout.setContentsMargins(14, 12, 14, 14)
            layout.setSpacing(12)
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
        self.trigger_combo = QComboBox()
        self.trigger_combo.addItems(['鼠标中键', '自定义热键', '双击按键'])
        trigger_map = {'mouse': '鼠标中键', 'keyboard': '自定义热键', 'double_press': '双击按键'}
        raw = self.settings.get('trigger_type', 'double_press')
        self.trigger_combo.setCurrentText(trigger_map.get(raw, '双击按键'))
        self.trigger_combo.currentTextChanged.connect(self._on_trigger_type_changed)
        inner.addRow('触发方式', self.trigger_combo)
        self.trigger_form = inner

        self.mouse_info = QLabel('点击鼠标中键呼出')
        self.mouse_info.setObjectName('helperText')
        inner.addRow(self.mouse_info)

        self.key_edit = HotkeyLineEdit()
        self.key_edit.setText(self.settings.get('trigger_key', ''))
        inner.addRow('全局快选热键', self.key_edit)

        self.double_key_combo = QComboBox()
        self.double_key_combo.addItems(['左Ctrl', '右Ctrl', '左Alt', '右Alt', '左Shift', '右Shift'])
        dk_map = {'<ctrl>': '左Ctrl', '<ctrl_r>': '右Ctrl', '<alt>': '左Alt',
                  '<alt_r>': '右Alt', '<shift>': '左Shift', '<shift_r>': '右Shift'}
        self.double_key_combo.setCurrentText(dk_map.get(self.settings.get('double_key', '<ctrl_r>'), '右Ctrl'))
        inner.addRow('双击按键', self.double_key_combo)
        general.addWidget(box)

        # ---- 吸附设置 -----------------------------------------------------
        box, inner = _section('吸附设置')
        self.dock_form = inner
        self.dock_enabled_check = QCheckBox('启用吸附模式')
        self.dock_enabled_check.setChecked(self.settings.get('dock_enabled', False))
        inner.addRow(self.dock_enabled_check)
        self.dock_pos_combo = QComboBox()
        self.dock_pos_combo.addItems(['右侧', '底部'])
        self.dock_pos_combo.setCurrentText(self.settings.get('dock_position', SETTINGS_DOCK_POSITION_DEFAULT))
        self.dock_pos_combo.currentTextChanged.connect(self._on_dock_pos_changed)
        inner.addRow('吸附位置', self.dock_pos_combo)
        self.dock_width_spin = QSpinBox()
        self.dock_width_spin.setRange(
            SETTINGS_DOCK_WIDTH_MIN, SETTINGS_DOCK_WIDTH_MAX
        )
        self.dock_width_spin.setValue(self.settings.get(
            'dock_width', SETTINGS_DOCK_WIDTH_DEFAULT
        ))
        self.dock_width_spin.setSuffix(' px')
        inner.addRow('窗口宽度', self.dock_width_spin)

        self.dock_filter_combo = QComboBox()
        self.dock_filter_combo.addItem('全部应用', 'all')
        self.dock_filter_combo.addItem('自定义应用', 'custom')
        mode, targets = dock_targets(self.settings)
        self.dock_filter_combo.setCurrentIndex(self.dock_filter_combo.findData(mode))
        inner.addRow('吸附目标', self.dock_filter_combo)

        self.dock_processes_widget = QWidget()
        proc_layout = QVBoxLayout(self.dock_processes_widget)
        proc_layout.setContentsMargins(0, 0, 0, 0)
        self.dock_process_list = QListWidget()
        self.dock_process_list.setMaximumHeight(118)
        self.dock_process_list.setAccessibleName('自定义应用列表')
        self.dock_process_list.addItems(targets)
        proc_layout.addWidget(self.dock_process_list)
        manual_row = QHBoxLayout()
        self.dock_processes_edit = QLineEdit()
        self.dock_processes_edit.setPlaceholderText('进程名，例如 Weixin.exe')
        self.dock_processes_edit.returnPressed.connect(self._add_typed_processes)
        manual_row.addWidget(self.dock_processes_edit, 1)
        add_process_btn = QPushButton('添加')
        add_process_btn.setAutoDefault(False)
        add_process_btn.clicked.connect(self._add_typed_processes)
        manual_row.addWidget(add_process_btn)
        proc_layout.addLayout(manual_row)
        actions = QHBoxLayout()
        open_app_btn = QPushButton('从打开的应用添加…')
        open_app_btn.clicked.connect(self._add_open_app)
        actions.addWidget(open_app_btn)
        remove_process_btn = QPushButton('移除所选')
        remove_process_btn.setEnabled(False)
        self.dock_process_list.currentItemChanged.connect(
            lambda item, _: remove_process_btn.setEnabled(item is not None),
        )
        remove_process_btn.clicked.connect(lambda: self.dock_process_list.takeItem(self.dock_process_list.currentRow()))
        actions.addWidget(remove_process_btn)
        proc_layout.addLayout(actions)
        inner.addRow('自定义应用列表', self.dock_processes_widget)
        dock.addWidget(box)

        # ---- 通用 -----------------------------------------------------
        box, inner = _section('通用与外观')
        self.search_check = QCheckBox('搜索窗跟随焦点')
        self.search_check.setChecked(self.settings.get('floating_search_enabled', True))
        inner.addRow(self.search_check)

        self.startup_check = QCheckBox('开机自启')
        self.startup_check.setChecked(self.settings.get('startup_enabled', False))
        inner.addRow(self.startup_check)

        self.restore_clipboard_check = QCheckBox('发送后恢复剪贴板')
        self.restore_clipboard_check.setChecked(
            self.settings.get('restore_clipboard_after_paste', False)
        )
        inner.addRow(self.restore_clipboard_check)

        self.send_mode_combo = QComboBox()
        self.send_mode_combo.addItem('仅粘贴（手动回车发送）', 'paste_only')
        self.send_mode_combo.addItem('粘贴并自动回车直发', 'paste_and_enter')
        sm_idx = self.send_mode_combo.findData(self.settings.get('send_mode', 'paste_only'))
        self.send_mode_combo.setCurrentIndex(max(0, sm_idx))
        inner.addRow('发送方式', self.send_mode_combo)
        self.theme_combo = QComboBox()
        self.theme_combo.setIconSize(QSize(29, 14))
        for key, label in THEME_LABELS.items():
            self.theme_combo.addItem(_theme_swatch(THEMES[key]), label, key)
        theme_idx = self.theme_combo.findData(self.settings.get('theme', 'light'))
        self.theme_combo.setCurrentIndex(max(0, theme_idx))
        inner.addRow('主题', self.theme_combo)
        self.font_size_spin = QSpinBox()
        self.font_size_spin.setRange(9, 16)
        self.font_size_spin.setValue(int(self.settings.get('list_font_size', 9) or 9))
        self.font_size_spin.setSuffix(' pt')
        inner.addRow('列表字号', self.font_size_spin)
        general.addWidget(box)

        # ---- AI 辅助（自带模型） -----------------------------------------
        ai_box, ai_inner = _section('AI 辅助回复（自带模型，可选）')
        self.ai_enabled_check = QCheckBox('启用 AI 辅助回复（自带 OpenAI 兼容模型）')
        self.ai_enabled_check.setChecked(self.settings.get('ai_enabled', False))
        self.ai_enabled_check.toggled.connect(self._on_ai_enabled_changed)
        ai_inner.addRow(self.ai_enabled_check)

        self.ai_fields_widget = QWidget()
        ai_layout = _form(self.ai_fields_widget)
        ai_layout.setContentsMargins(0, 0, 0, 0)

        self.ai_base_url_edit = QLineEdit()
        self.ai_base_url_edit.setPlaceholderText(AI_BASE_URL_DEFAULT)
        self.ai_base_url_edit.setText((self.settings.get('ai_base_url') or '').strip() or AI_BASE_URL_DEFAULT)
        ai_layout.addRow('接口地址', self.ai_base_url_edit)
        self.ai_model_edit = QLineEdit()
        self.ai_model_edit.setPlaceholderText(AI_MODEL_DEFAULT)
        self.ai_model_edit.setText((self.settings.get('ai_model') or '').strip() or AI_MODEL_DEFAULT)
        ai_layout.addRow('模型名称', self.ai_model_edit)

        self.ai_key_edit = QLineEdit()
        self.ai_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_key_edit.setPlaceholderText('由当前 Windows 用户加密保存')
        try:
            self.ai_key_edit.setText(read_api_key(self.settings))
        except CredentialError as error:
            self.ai_key_edit.setPlaceholderText('旧密钥无法解密，请重新填写')
            self.ai_key_edit.setToolTip(str(error))
        self._initial_api_key = self.ai_key_edit.text()
        ai_layout.addRow('API Key', self.ai_key_edit)
        self.ai_template_combo = QComboBox()
        for name, tpl in AI_PROMPT_TEMPLATES:
            self.ai_template_combo.addItem(name, tpl)
        self.ai_template_combo.addItem('自定义提示词', '__custom__')
        current_prompt = resolve_system_prompt(self.settings.get('ai_system_prompt'))
        tpl_idx = self.ai_template_combo.findData(current_prompt)
        if tpl_idx >= 0:
            self.ai_template_combo.setCurrentIndex(tpl_idx)
        else:
            self.ai_template_combo.setCurrentIndex(self.ai_template_combo.count() - 1)
        self.ai_template_combo.currentIndexChanged.connect(self._on_ai_template_changed)
        ai_layout.addRow('提示词模板', self.ai_template_combo)

        self.ai_prompt_edit = QPlainTextEdit()
        self.ai_prompt_edit.setMinimumHeight(self.fontMetrics().lineSpacing() * 5)
        self.ai_prompt_edit.setPlaceholderText('定义 AI 客服的角色、语气、字数与边界要求')
        self.ai_prompt_edit.setPlainText(current_prompt)
        self.ai_prompt_edit.textChanged.connect(self._on_ai_prompt_edited)
        ai_layout.addRow('默认提示词', self.ai_prompt_edit)

        ai_inner.addRow(self.ai_fields_widget)
        ai.addWidget(ai_box)

        # ---- 定时备份 -----------------------------------------------------
        self.backup_section = BackupSection(self.settings)
        data.addWidget(self.backup_section)

        actions_box, data_actions = _section('数据工具')
        manage = QPushButton('数据管理')
        manage.clicked.connect(self._open_data_management)
        data_actions.addRow(manage)
        stats_btn = QPushButton('使用统计')
        stats_btn.clicked.connect(self._open_usage_stats)
        data_actions.addRow(stats_btn)
        data.addWidget(actions_box)

        bottom_row = QHBoxLayout()
        bottom_row.addStretch()

        button_box = QDialogButtonBox()
        button_box.addButton('确定', QDialogButtonBox.ButtonRole.AcceptRole)
        button_box.addButton('取消', QDialogButtonBox.ButtonRole.RejectRole)
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        bottom_row.addWidget(button_box)
        outer_layout.addLayout(bottom_row)

        self._on_trigger_type_changed(self.trigger_combo.currentText())
        self._on_dock_pos_changed(self.dock_pos_combo.currentText())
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
        include_settings = QCheckBox('导入 / 导出时同时迁移设置', dialog)
        include_settings.setToolTip('默认只迁移话术和分组。导入时保留本机设置。')
        layout.addWidget(include_settings)
        sections = (
            ('ZIP（含图片和附件）', (
                ('导出 ZIP…', lambda: self.parent_app.export_zip_data(include_settings=include_settings.isChecked())),
                ('导入 ZIP…', lambda: self.parent_app.import_zip_data(include_settings=include_settings.isChecked())),
            )),
            ('JSON（不含图片和附件）', (
                ('导出 JSON…', lambda: self.parent_app.export_data(include_settings=include_settings.isChecked())),
                ('导入 JSON…', lambda: self.parent_app.import_data(include_settings=include_settings.isChecked())),
            )),
            ('恢复与清理', (
                ('从历史备份恢复…', lambda: self.parent_app.open_backup_restore_dialog(dialog)),
                ('清理未引用附件…', self.parent_app._clean_unused_files),
                ('管理媒体回收区…', lambda: self.parent_app.open_trash_dialog(dialog)),
            )),
        )
        for title, actions in sections:
            section = QGroupBox(title)
            row = QHBoxLayout(section)
            for label, callback in actions:
                button = QPushButton(label)
                button.clicked.connect(callback)
                row.addWidget(button)
            layout.addWidget(section)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.exec()
        dialog.deleteLater()

    # ---- 视图联动 -----------------------------------------------------

    def _on_dock_pos_changed(self, pos):
        self.dock_form.setRowVisible(self.dock_width_spin, pos == '右侧')

    def _dock_processes(self):
        return [self.dock_process_list.item(row).text() for row in range(self.dock_process_list.count())]

    def _append_dock_processes(self, processes):
        existing = set(self._dock_processes())
        self.dock_process_list.addItems([process for process in normalize_process_list(processes)
                                        if process not in existing])

    def _add_typed_processes(self):
        self._append_dock_processes(self.dock_processes_edit.text())
        self.dock_processes_edit.clear()

    def _add_open_app(self):
        process = choose_open_app(self, self._dock_processes())
        if process:
            self._append_dock_processes([process])

    def _on_trigger_type_changed(self, trigger_type):
        self.trigger_form.setRowVisible(self.key_edit, trigger_type == '自定义热键')
        self.trigger_form.setRowVisible(self.double_key_combo, trigger_type == '双击按键')
        self.trigger_form.setRowVisible(self.mouse_info, trigger_type == '鼠标中键')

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
            'dock_position': self.dock_pos_combo.currentText(),
            'dock_width': self.dock_width_spin.value(),
            'dock_enabled': self.dock_enabled_check.isChecked(),
            'dock_filter_mode': self.dock_filter_combo.currentData() or 'all',
            'dock_target_processes': self._dock_processes(),
            'send_mode': self.send_mode_combo.currentData() or 'paste_only',
            'restore_clipboard_after_paste': self.restore_clipboard_check.isChecked(),
            'theme': self.theme_combo.currentData() or 'light',
            'list_font_size': self.font_size_spin.value(),
            'ai_enabled': self.ai_enabled_check.isChecked(),
            'ai_base_url': self.ai_base_url_edit.text().strip() or AI_BASE_URL_DEFAULT,
            'ai_model': self.ai_model_edit.text().strip() or AI_MODEL_DEFAULT,
            'ai_system_prompt': self.ai_prompt_edit.toPlainText().strip() or DEFAULT_SYSTEM_PROMPT,
        }
        if self.ai_key_edit.text() != self._initial_api_key:
            result[LEGACY_KEY] = self.ai_key_edit.text().strip()
        result.update(self.backup_section.values())
        return result
