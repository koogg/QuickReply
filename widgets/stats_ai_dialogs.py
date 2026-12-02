"""本机使用统计弹窗与“本地召回 + 自带模型”AI 辅助回复弹窗。"""

from html import escape

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QListWidget, QTextEdit, QMessageBox, QGroupBox, QGridLayout,
    QComboBox, QPlainTextEdit,
)

from services.ai_assistant import (
    AI_PROMPT_TEMPLATES, AIReplyWorker, DEFAULT_SYSTEM_PROMPT,
    build_chat_messages, recall_relevant_entries,
)
from services.stats_service import summarize_usage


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
    """本地召回参考话术 + 自带 OpenAI 兼容模型生成回复草稿（不自动发送）。"""

    def __init__(self, data, group_order, settings, on_paste_text,
                 *, target_hwnd=None, target_focus_hwnd=None, parent=None):
        super().__init__(parent)
        self.data = data
        self.group_order = group_order
        self.settings = settings or {}
        self.on_paste_text = on_paste_text
        self.target_hwnd = target_hwnd
        self.target_focus_hwnd = target_focus_hwnd
        self._worker = None

        self.setWindowTitle('AI 辅助回复（本地召回 + 自带模型）')
        self.setMinimumSize(560, 480)
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel('输入或粘贴客户提问：'))
        self.query_edit = QTextEdit(self)
        self.query_edit.setMaximumHeight(90)
        self.query_edit.setPlaceholderText('例如：你们什么时候发货，发什么快递？')
        self.query_edit.textChanged.connect(self._refresh_recalled)
        layout.addWidget(self.query_edit)

        layout.addWidget(QLabel('本地话术库召回参考（可直接双击粘贴）：'))
        self.recall_list = QListWidget(self)
        self.recall_list.setMaximumHeight(130)
        self.recall_list.itemDoubleClicked.connect(self._paste_recalled_item)
        layout.addWidget(self.recall_list)

        prompt_row = QHBoxLayout()
        prompt_row.addWidget(QLabel('回复风格提示词:'))
        self.prompt_combo = QComboBox(self)
        default_prompt = (self.settings.get('ai_system_prompt') or '').strip() or DEFAULT_SYSTEM_PROMPT
        self.prompt_combo.addItem('默认提示词（设置）', default_prompt)
        for name, tpl in AI_PROMPT_TEMPLATES:
            self.prompt_combo.addItem(name, tpl)
        self.prompt_combo.currentIndexChanged.connect(self._on_prompt_template_changed)
        prompt_row.addWidget(self.prompt_combo, 1)
        self.toggle_prompt_btn = QPushButton('查看/微调提示词')
        self.toggle_prompt_btn.setCheckable(True)
        self.toggle_prompt_btn.toggled.connect(self._toggle_prompt_editor)
        prompt_row.addWidget(self.toggle_prompt_btn)
        layout.addLayout(prompt_row)

        self.prompt_edit = QPlainTextEdit(self)
        self.prompt_edit.setMaximumHeight(72)
        self.prompt_edit.setPlainText(default_prompt)
        self.prompt_edit.hide()
        layout.addWidget(self.prompt_edit)

        action_row = QHBoxLayout()
        self.generate_btn = QPushButton('AI 生成建议回复')
        self.generate_btn.setObjectName('primaryButton')
        self.generate_btn.clicked.connect(self._generate_reply)
        action_row.addWidget(self.generate_btn)
        self.status_label = QLabel('提示：生成结果仅填充在下方，请人工核对后再粘贴。')
        self.status_label.setObjectName('helperText')
        action_row.addWidget(self.status_label, 1)
        layout.addLayout(action_row)

        layout.addWidget(QLabel('建议回复草稿（可编辑）：'))
        self.reply_edit = QTextEdit(self)
        layout.addWidget(self.reply_edit, 1)

        bottom_row = QHBoxLayout()
        self.paste_btn = QPushButton('粘贴到聊天窗口')
        self.paste_btn.clicked.connect(self._paste_generated)
        bottom_row.addStretch()
        bottom_row.addWidget(self.paste_btn)
        close_btn = QPushButton('关闭')
        close_btn.clicked.connect(self.reject)
        bottom_row.addWidget(close_btn)
        layout.addLayout(bottom_row)

        self._recalled = []

    def _refresh_recalled(self):
        top_k = int(self.settings.get('ai_top_k', 5) or 5)
        self._recalled = recall_relevant_entries(
            self.query_edit.toPlainText(), self.data, self.group_order, top_k=top_k,
        )
        self.recall_list.clear()
        for item in self._recalled:
            self.recall_list.addItem(f"[{item['group']}] {item['preview']}")

    def _on_prompt_template_changed(self):
        prompt = self.prompt_combo.currentData() or DEFAULT_SYSTEM_PROMPT
        self.prompt_edit.setPlainText(prompt)

    def _toggle_prompt_editor(self, visible):
        self.prompt_edit.setVisible(bool(visible))

    def _generate_reply(self):
        if not self.settings.get('ai_enabled', False):
            QMessageBox.information(self, '未启用 AI', '请先在「设置 → AI 辅助」中启用并填写模型配置。')
            return
        query = self.query_edit.toPlainText().strip()
        if not query:
            QMessageBox.warning(self, '提示', '请先输入客户问题。')
            return
        if self._worker and self._worker.isRunning():
            return
        self._refresh_recalled()
        active_prompt = self.prompt_edit.toPlainText().strip() or DEFAULT_SYSTEM_PROMPT
        messages = build_chat_messages(
            query, self._recalled, active_prompt,
        )
        self.generate_btn.setEnabled(False)
        self.status_label.setText('正在调用模型生成建议，请稍候…')
        self._worker = AIReplyWorker(
            self.settings.get('ai_base_url', ''),
            self.settings.get('ai_api_key', ''),
            self.settings.get('ai_model', ''),
            messages,
            self,
        )
        self._worker.finished_reply.connect(self._on_worker_finished)
        self._worker.start()

    def _on_worker_finished(self, reply, err):
        self.generate_btn.setEnabled(True)
        if err:
            self.status_label.setText(f'生成失败：{err}')
            QMessageBox.warning(self, 'AI 生成失败', err)
            return
        self.reply_edit.setPlainText(reply)
        self.status_label.setText('已生成建议回复，请核对后粘贴。')

    def _paste_recalled_item(self, list_item):
        row = self.recall_list.row(list_item)
        if 0 <= row < len(self._recalled):
            rec = self._recalled[row]
            entry = self.data.get(rec['group'], [])[rec['index']]
            html = entry.get('html_content', '')
            self.accept()
            self.on_paste_text(
                html,
                target_hwnd=self.target_hwnd,
                target_focus_hwnd=self.target_focus_hwnd,
                auto_enter=False,
            )

    def _paste_generated(self):
        text = self.reply_edit.toPlainText().strip()
        if not text:
            QMessageBox.warning(self, '提示', '当前没有可粘贴的建议文本。')
            return
        lines = text.replace('\r\n', '\n').split('\n')
        html = ''.join(f'<p>{escape(line) if line else "<br/>"}</p>' for line in lines)
        self.accept()
        self.on_paste_text(
            html,
            target_hwnd=self.target_hwnd,
            target_focus_hwnd=self.target_focus_hwnd,
            auto_enter=False,
        )
