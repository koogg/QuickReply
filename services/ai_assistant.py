"""使用自带 OpenAI 兼容模型生成客服草稿。"""

import json
import urllib.error
import urllib.request

from PyQt6.QtCore import QThread, pyqtSignal, pyqtSlot

AI_PROMPT_TEMPLATES = (
    (
        '电商客服标准回复',
        '你是一名专业、热情的电商客服。请根据客户提供的信息回答问题；'
        '语气亲切自然、条理清晰、控制在2~4句话内；如涉及未给出的价格、库存或特殊承诺，'
        '请提示需要人工核实，不要编造信息。',
    ),
    (
        '简洁高效直接回复',
        '你是专业客服。请用简练、礼貌的中文直接回答客户问题，'
        '不寒暄、不啰嗦，必要时分点说明；信息不足时请提示人工确认。',
    ),
    (
        '售后安抚与处理',
        '你是资深售后客服。请先简短安抚客户情绪，再根据已知信息说明可行的处理步骤；'
        '不得擅自承诺赔付、退款或未确认的退换货政策。',
    ),
    (
        '售前导购促单',
        '你是热情专业的售前顾问。请根据已知信息解答产品卖点、规格、优惠或发货问题，'
        '语气积极友好并适当引导下单咨询；不确定的参数请提示人工核实。',
    ),
)

DEFAULT_SYSTEM_PROMPT = AI_PROMPT_TEMPLATES[0][1]

_OLD_BUILTIN_PROMPTS = (
    '你是一名专业、热情的电商客服。请优先依据【本地话术库参考】回答客户问题；'
    '语气亲切自然、条理清晰、控制在2~4句话内；如涉及未给出的价格、库存或特殊承诺，'
    '请提示需要人工核实，不要编造信息。',
    '你是专业客服。请直接提取【本地话术库参考】中的核心结论，用最简练礼貌的中文回复客户，'
    '不寒暄、不啰嗦，必要时分点说明；未在参考中覆盖的内容请提示人工确认。',
    '你是资深售后客服。请先简短共情安抚客户情绪，再优先依据【本地话术库参考】给出清晰的'
    '退换货、物流核查或处理步骤；严禁擅自承诺参考话术之外的赔付或退款方案。',
    '你是热情专业的售前顾问。请结合【本地话术库参考】解答产品卖点、规格、优惠或发货问题，'
    '语气积极友好并适当引导下单咨询；不确定的参数请提示人工核实。',
)
_PROMPT_UPDATES = dict(zip(_OLD_BUILTIN_PROMPTS, (body for _, body in AI_PROMPT_TEMPLATES)))


def resolve_system_prompt(prompt):
    """更新历史内置模板，保留自定义提示词。"""
    text = (prompt or '').strip() or DEFAULT_SYSTEM_PROMPT
    return _PROMPT_UPDATES.get(text, text)


def build_chat_messages(query, system_prompt=''):
    return [
        {'role': 'system', 'content': resolve_system_prompt(system_prompt)},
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
        self.wait()

    def run(self):
        reply, err = request_ai_reply(
            self.base_url, self.api_key, self.model, self.messages,
        )
        self.finished_reply.emit(reply, err)
