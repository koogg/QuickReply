"""本机使用统计和 AI 辅助回复弹窗。"""

import os
from ctypes import windll
from html import escape

import win32gui
import win32process
from PyQt6.QtCore import Qt, QTimer

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QTextEdit, QMessageBox, QGroupBox, QGridLayout,
    QComboBox, QPlainTextEdit, QApplication,
)

from config import AI_BASE_URL_DEFAULT, AI_MODEL_DEFAULT
from services.ai_assistant import AIReplyWorker, build_chat_messages, running_requests
from services.ai_prompts import PROMPT_NAMES, load_prompts, prompt_settings
from services.stats_service import summarize_usage
from services.ai_credentials import CredentialError, read_api_key
from widgets.app_ui import toolbar_icon
from services.window_activation import get_focused_window
from services.window_filters import is_shell_surface_window


def _external_window_title(hwnd):
    try:
        if (hwnd and win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd)
                and win32process.GetWindowThreadProcessId(hwnd)[1] != os.getpid()
                and not is_shell_surface_window(hwnd, win32gui)):
            return win32gui.GetWindowText(hwnd).strip()
    except win32gui.error:
        pass
    return ''


def _window_owner(hwnd):
    try:
        return win32process.GetWindowThreadProcessId(hwnd)
    except win32process.error:
        return None


class UsageStatsDialog(QDialog):
    """展示纯本地统计数据（今日/近30日/累计发送、Top 10 常用话术与分组分布）。"""

    def __init__(self, data, group_order, settings, on_clear=None, parent=None):
        super().__init__(parent)
        self.data = data
        self.group_order = group_order
        self.settings = settings
        self.on_clear = on_clear
        self.setWindowTitle('本机使用统计（数据仅存本地）')
        self.setMinimumSize(500, 420)

        layout = QVBoxLayout(self)

        summary_box = QGroupBox('发送概览')
        grid = QGridLayout(summary_box)
        self.summary_labels = {}
        for col, (key, title) in enumerate((
            ('total_entries', '话术总数'),
            ('today_sends', '今日发送'),
            ('last_30_days_sends', '近 30 日发送'),
            ('total_sends', '累计发送'),
        )):
            grid.addWidget(QLabel(title), 0, col)
            val_label = QLabel('0')
            grid.addWidget(val_label, 1, col)
            self.summary_labels[key] = val_label
        layout.addWidget(summary_box)

        layout.addWidget(QLabel('常用话术 Top 10：'))
        self.top_list = QListWidget(self)
        layout.addWidget(self.top_list, 1)

        layout.addWidget(QLabel('分组分布：'))
        self.group_list = QListWidget(self)
        self.group_list.setMaximumHeight(110)
        layout.addWidget(self.group_list)

        btn_row = QHBoxLayout()
        self.clear_btn = QPushButton('清空统计')
        self.clear_btn.clicked.connect(self._handle_clear)
        btn_row.addWidget(self.clear_btn)
        btn_row.addStretch()
        close_btn = QPushButton('关闭')
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._reload()

    def _reload(self):
        stats = summarize_usage(self.data, self.group_order, self.settings)
        for key, lbl in self.summary_labels.items():
            lbl.setText(str(stats[key]))
        self.top_list.clear()
        for rank, row in enumerate(stats['top_entries'], start=1):
            self.top_list.addItem(
                f"{rank}. [{row['group']}] {row['preview']}  — {row['use_count']} 次"
            )
        if self.top_list.count() == 0:
            self.top_list.addItem('暂无发送记录')
        self.group_list.clear()
        for group, count, sends in stats['group_totals']:
            self.group_list.addItem(f'{group}：{count} 条话术，累计发送 {sends} 次')

    def _handle_clear(self):
        confirm = QMessageBox.question(
            self, '确认清空', '确定清空所有本机发送统计计数吗？（不会删除话术内容）',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm == QMessageBox.StandardButton.Yes and self.on_clear:
            self.on_clear()
            self._reload()


class AIReplyDialog(QDialog):
    """使用配置的模型生成可编辑的回复草稿。"""

    def __init__(self, settings, on_paste_text,
                 *, target_hwnd=None, target_focus_hwnd=None,
                 remembered_target=None, parent=None, on_save_prompt=None):
        super().__init__(parent)
        self.settings = settings or {}
        self.on_paste_text = on_paste_text
        self.on_save_prompt = on_save_prompt
        self.remembered_target = None
        if remembered_target:
            hwnd, focus, owner = remembered_target
            if _external_window_title(hwnd) and _window_owner(hwnd) == owner:
                self.remembered_target = remembered_target
                target_hwnd, target_focus_hwnd = hwnd, focus
        title = _external_window_title(target_hwnd)
        self.target_hwnd = target_hwnd if title else None
        self.target_focus_hwnd = target_focus_hwnd if title else None
        self._target_timer = QTimer(self)
        self._target_timer.setInterval(120)
        self._target_timer.timeout.connect(self._capture_paste_target)
        self.finished.connect(self._target_timer.stop)
        self.finished.connect(self._discard_reply)
        self._worker = None

        self.setWindowTitle('AI 辅助回复')
        self.setWindowIcon(toolbar_icon('ai'))
        self.setMinimumSize(560, 380)
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel('输入或粘贴客户提问：'))
        self.query_edit = QTextEdit(self)
        self.query_edit.setMaximumHeight(90)
        self.query_edit.setPlaceholderText('例如：你们什么时候发货，发什么快递？')
        layout.addWidget(self.query_edit)

        prompt_row = QHBoxLayout()
        prompt_row.addWidget(QLabel('提示词模板'))
        self.prompt_combo = QComboBox(self)
        self._default_prompt_id, self._saved_prompts = load_prompts(self.settings)
        self._draft_prompts = self._saved_prompts.copy()
        for key, name in PROMPT_NAMES.items():
            suffix = '（默认）' if key == self._default_prompt_id else ''
            self.prompt_combo.addItem(name + suffix, key)
        self.prompt_combo.setCurrentIndex(self.prompt_combo.findData(self._default_prompt_id))
        prompt_row.addWidget(self.prompt_combo, 1)
        self.toggle_prompt_btn = QPushButton('查看/微调提示词')
        self.toggle_prompt_btn.setCheckable(True)
        self.toggle_prompt_btn.toggled.connect(self._toggle_prompt_editor)
        prompt_row.addWidget(self.toggle_prompt_btn)
        layout.addLayout(prompt_row)

        self.prompt_edit = QPlainTextEdit(self)
        self.prompt_edit.setMinimumHeight(self.fontMetrics().lineSpacing() * 6)
        self.prompt_edit.setPlaceholderText('请输入本次回复使用的提示词')
        layout.addWidget(self.prompt_edit)
        save_row = QHBoxLayout()
        self.prompt_note = QLabel('未保存的微调仅在本次窗口有效。')
        self.prompt_note.setObjectName('helperText')
        save_row.addWidget(self.prompt_note, 1)
        self.save_prompt_btn = QPushButton('保存到当前模板')
        self.save_prompt_btn.setAutoDefault(False)
        self.save_prompt_btn.clicked.connect(self._save_prompt)
        save_row.addWidget(self.save_prompt_btn)
        layout.addLayout(save_row)
        self.prompt_combo.currentIndexChanged.connect(self._on_prompt_template_changed)
        self.prompt_edit.textChanged.connect(self._prompt_changed)
        self._on_prompt_template_changed()
        self._toggle_prompt_editor(False)

        action_row = QHBoxLayout()
        self.generate_btn = QPushButton('AI 生成建议回复')
        self.generate_btn.setObjectName('primaryButton')
        self.generate_btn.clicked.connect(self._generate_reply)
        action_row.addWidget(self.generate_btn)
        self.status_label = QLabel('生成结果显示在下方，可核对和编辑。')
        self.status_label.setObjectName('helperText')
        action_row.addWidget(self.status_label, 1)
        layout.addLayout(action_row)

        layout.addWidget(QLabel('建议回复草稿（可编辑）：'))
        self.reply_edit = QTextEdit(self)
        layout.addWidget(self.reply_edit, 1)

        target_row = QHBoxLayout()
        self.target_label = QLabel(f'粘贴目标：{title}' if title else '尚未选择聊天窗口')
        self.target_label.setTextFormat(Qt.TextFormat.PlainText)
        self.target_label.setWordWrap(True)
        target_row.addWidget(self.target_label, 1)
        select_target_btn = QPushButton('选择聊天窗口')
        select_target_btn.clicked.connect(self._select_paste_target)
        target_row.addWidget(select_target_btn)
        layout.addLayout(target_row)

        bottom_row = QHBoxLayout()
        bottom_row.addStretch()
        self.fill_btn = QPushButton('填入')
        self.fill_btn.setToolTip('填入聊天输入框，可继续编辑')
        self.fill_btn.clicked.connect(lambda: self._deliver_draft(auto_enter=False))
        self.send_btn = QPushButton('发送')
        self.send_btn.setObjectName('directSendButton')
        self.send_btn.setToolTip('填入聊天输入框并按回车发送')
        self.send_btn.setAutoDefault(False)
        self.send_btn.clicked.connect(lambda: self._deliver_draft(auto_enter=True))
        for button in (self.fill_btn, self.send_btn):
            button.setEnabled(False)
            bottom_row.addWidget(button)
        self.reply_edit.textChanged.connect(self._update_draft_actions)
        close_btn = QPushButton('关闭')
        close_btn.clicked.connect(self.reject)
        bottom_row.addWidget(close_btn)
        layout.addLayout(bottom_row)

    def _on_prompt_template_changed(self):
        self.prompt_edit.setPlainText(self._draft_prompts[self.prompt_combo.currentData()])
        self._prompt_changed()

    def _prompt_changed(self):
        key = self.prompt_combo.currentData()
        text = self.prompt_edit.toPlainText()
        self._draft_prompts[key] = text
        self.save_prompt_btn.setEnabled(bool(text.strip()) and text.strip() != self._saved_prompts[key])
        self.prompt_note.setText('未保存的微调仅在本次窗口有效。')

    def _save_prompt(self):
        key = self.prompt_combo.currentData()
        text = self._draft_prompts[key].strip()
        if not self.on_save_prompt or not text:
            return
        updated = {**self._saved_prompts, key: text}
        if self.on_save_prompt(prompt_settings(self._default_prompt_id, updated)):
            self._saved_prompts = updated
            self.save_prompt_btn.setEnabled(False)
            self.prompt_note.setText(f'已保存到「{PROMPT_NAMES[key]}」。')
        else:
            self.prompt_note.setText('保存失败，微调内容已保留，可重试。')

    def _toggle_prompt_editor(self, visible):
        self.prompt_edit.setVisible(visible)
        self.prompt_note.setVisible(visible)
        self.save_prompt_btn.setVisible(visible and self.on_save_prompt is not None)

    def _discard_reply(self):
        if self._worker is not None:
            self._worker.requestInterruption()

    def _generate_reply(self):
        if not self.settings.get('ai_enabled', False):
            QMessageBox.information(self, '未启用 AI', '请先在「设置 → AI 辅助」中启用并填写模型配置。')
            return
        query = self.query_edit.toPlainText().strip()
        if not query:
            QMessageBox.warning(self, '提示', '请先输入客户问题。')
            return
        if self._worker is not None:
            return
        app = QApplication.instance()
        if running_requests(app) or app.property('quickreply_exiting'):
            self.status_label.setText('上一条请求尚未结束，请稍后再试。')
            return
        try:
            api_key = read_api_key(self.settings)
        except CredentialError as error:
            QMessageBox.warning(self, 'API Key 无法读取', str(error))
            return
        if not self.prompt_edit.toPlainText().strip():
            self.toggle_prompt_btn.setChecked(True)
            self.prompt_edit.setFocus()
            self.prompt_note.setText('请填写提示词或选择其他模板。')
            return
        messages = build_chat_messages(query, self.prompt_edit.toPlainText())
        self.generate_btn.setEnabled(False)
        self.status_label.setText('正在调用模型生成建议，请稍候…')
        worker = self._worker = AIReplyWorker(
            (self.settings.get('ai_base_url') or '').strip() or AI_BASE_URL_DEFAULT,
            api_key,
            (self.settings.get('ai_model') or '').strip() or AI_MODEL_DEFAULT,
            messages,
            app,
        )
        worker.finished_reply.connect(self._on_worker_finished)
        worker.finished.connect(self._clear_worker)
        worker.finished.connect(worker.deleteLater)
        app.aboutToQuit.connect(worker.wait_for_shutdown)
        worker.start()

    def _clear_worker(self):
        self._worker = None

    def _on_worker_finished(self, reply, err):
        if not self.isVisible():
            return
        self.generate_btn.setEnabled(True)
        if err:
            self.status_label.setText(f'生成失败：{err}')
            QMessageBox.warning(self, 'AI 生成失败', err)
            return
        self.reply_edit.setPlainText(reply)
        self.status_label.setText('已生成建议回复，请核对后填入或发送。')

    def _update_draft_actions(self):
        has_draft = bool(self.reply_edit.toPlainText().strip())
        self.fill_btn.setEnabled(has_draft)
        self.send_btn.setEnabled(has_draft)

    def _deliver_draft(self, *, auto_enter):
        text = self.reply_edit.toPlainText().strip()
        if not text:
            return
        lines = text.replace('\r\n', '\n').split('\n')
        html = ''.join(f'<p>{escape(line) if line else "<br/>"}</p>' for line in lines)
        if self._target_timer.isActive():
            self._capture_paste_target()
        remembered = self.remembered_target
        if (not _external_window_title(self.target_hwnd)
                or (remembered and remembered[0] == self.target_hwnd
                    and _window_owner(self.target_hwnd) != remembered[2])):
            if remembered and remembered[0] == self.target_hwnd:
                self.remembered_target = None
            self._select_paste_target()
            return
        callback = self.on_paste_text
        target_hwnd = self.target_hwnd
        target_focus_hwnd = self.target_focus_hwnd
        self.accept()
        QTimer.singleShot(0, lambda: callback(
            html, target_hwnd=target_hwnd, target_focus_hwnd=target_focus_hwnd,
            auto_enter=auto_enter, normalize_legacy_breaks=False,
        ))

    def _select_paste_target(self):
        self.target_hwnd = self.target_focus_hwnd = None
        self.target_label.setText('请切换到聊天窗口，点击消息输入框，再返回这里。')
        self._target_timer.start()

    def _capture_paste_target(self):
        hwnd = win32gui.GetForegroundWindow()
        title = _external_window_title(hwnd)
        if title and not win32gui.IsIconic(hwnd):
            self.target_hwnd = hwnd
            self.target_focus_hwnd = get_focused_window(hwnd, win32gui, windll.user32)
        elif self.isActiveWindow() and self.target_hwnd:
            self._target_timer.stop()
            title = _external_window_title(self.target_hwnd)
            owner = _window_owner(self.target_hwnd) if title else None
            if not owner:
                self._select_paste_target()
                return
            self.remembered_target = (self.target_hwnd, self.target_focus_hwnd, owner)
            self.target_label.setText(f'粘贴目标：{title}')
