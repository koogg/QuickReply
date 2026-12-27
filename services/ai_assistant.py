"""使用自带 OpenAI 兼容模型生成客服草稿。"""

import json
import urllib.error
import urllib.request

from PyQt6.QtCore import QThread, pyqtSignal, pyqtSlot

from services.ai_prompts import AI_PROMPT_TEMPLATES, DEFAULT_SYSTEM_PROMPT, resolve_system_prompt


def build_chat_messages(query, system_prompt=''):
    return [
        {'role': 'system', 'content': (system_prompt or '').strip() or DEFAULT_SYSTEM_PROMPT},
        {'role': 'user', 'content': (query or '').strip()},
    ]


def request_ai_reply(base_url, api_key, model, messages, *, timeout=25, opener=None):
    """调用 OpenAI 兼容 chat completions 接口，返回 (reply_text, error_message)。"""
    base = (base_url or '').strip().rstrip('/')
    key = (api_key or '').strip()
    mdl = (model or '').strip()
    if not base or not key or not mdl:
        return '', '请先在设置中填写 API Base URL、API Key 和模型名称。'
    endpoint = base if base.endswith('/chat/completions') else f'{base}/chat/completions'
    if not endpoint.startswith(('https://', 'http://')):
        return '', 'API Base URL 必须以 https:// 或 http:// 开头。'

    payload = json.dumps({
        'model': mdl,
        'messages': messages,
        'temperature': 0.4,
    }, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(
        endpoint,
        data=payload,
        method='POST',
        headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {key}',
        },
    )
    try:
        open_fn = opener if opener is not None else urllib.request.urlopen
        with open_fn(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8', errors='replace')
        data = json.loads(raw)
        choices = data.get('choices') or []
        if not choices:
            return '', f'接口返回缺少 choices: {raw[:200]}'
        msg = choices[0].get('message') or {}
        content = (msg.get('content') or '').strip()
        if not content:
            return '', '模型未返回有效文本内容。'
        return content, ''
    except urllib.error.HTTPError as e:
        detail = ''
        try:
            detail = e.read().decode('utf-8', errors='replace')[:200]
        except Exception:
            pass
        return '', f'HTTP {e.code} 请求失败: {detail or e.reason}'
    except Exception as e:
        return '', f'AI 请求异常: {e}'


class AIReplyWorker(QThread):
    """在后台线程执行 AI 请求，完成后通知主线程。"""

    finished_reply = pyqtSignal(str, str)

    def __init__(self, base_url, api_key, model, messages, parent=None):
        super().__init__(parent)
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.messages = messages

    @pyqtSlot()
    def wait_for_shutdown(self):
        # Qt 在对象销毁时会断开这个槽。
        self.requestInterruption()
        self.wait()

    def run(self):
        reply, err = request_ai_reply(
            self.base_url, self.api_key, self.model, self.messages,
        )
        if not self.isInterruptionRequested():
            self.finished_reply.emit(reply, err)


def running_requests(app):
    return [worker for worker in app.findChildren(AIReplyWorker) if worker.isRunning()]
