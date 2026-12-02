"""本地话术召回 + 自带 OpenAI 兼容 API Key 的可选 AI 辅助回复服务。"""

import json
import re
import urllib.error
import urllib.request

from PyQt6.QtCore import QThread, pyqtSignal

from utils import extract_preview, get_entry_preview

AI_PROMPT_TEMPLATES = (
    (
        '电商客服标准回复',
        '你是一名专业、热情的电商客服。请优先依据【本地话术库参考】回答客户问题；'
        '语气亲切自然、条理清晰、控制在2~4句话内；如涉及未给出的价格、库存或特殊承诺，'
        '请提示需要人工核实，不要编造信息。',
    ),
    (
        '简洁高效直接回复',
        '你是专业客服。请直接提取【本地话术库参考】中的核心结论，用最简练礼貌的中文回复客户，'
        '不寒暄、不啰嗦，必要时分点说明；未在参考中覆盖的内容请提示人工确认。',
    ),
    (
        '售后安抚与处理',
        '你是资深售后客服。请先简短共情安抚客户情绪，再优先依据【本地话术库参考】给出清晰的'
        '退换货、物流核查或处理步骤；严禁擅自承诺参考话术之外的赔付或退款方案。',
    ),
    (
        '售前导购促单',
        '你是热情专业的售前顾问。请结合【本地话术库参考】解答产品卖点、规格、优惠或发货问题，'
        '语气积极友好并适当引导下单咨询；不确定的参数请提示人工核实。',
    ),
)

DEFAULT_SYSTEM_PROMPT = AI_PROMPT_TEMPLATES[0][1]

_ASCII_TOKEN_RE = re.compile(r'[a-z0-9]+', re.IGNORECASE)
_CJK_RUN_RE = re.compile(r'[\u4e00-\u9fff]+')


def _tokenize_query(text):
    text = (text or '').strip().lower()
    tokens = set(_ASCII_TOKEN_RE.findall(text))
    for run in _CJK_RUN_RE.findall(text):
        if len(run) == 1:
            tokens.add(run)
        else:
            tokens.add(run)
            for i in range(len(run) - 1):
                tokens.add(run[i:i + 2])
    return [t for t in tokens if t]


def recall_relevant_entries(query, data, group_order, *, top_k=5):
    """从本地话术库召回与客户问题最相关的 Top-K 条目。"""
    tokens = _tokenize_query(query)
    if not tokens or top_k <= 0:
        return []

    scored = []
    for group in group_order or []:
        for idx, entry in enumerate((data or {}).get(group, [])):
            title = (entry.get('title', '') or '').strip()
            plain = extract_preview(entry.get('html_content', ''))
            tags = entry.get('tags', [])
            title_l = title.lower()
            plain_l = plain.lower()
            tags_l = ' '.join(tags).lower()
            group_l = group.lower()

            score = 0.0
            for tok in tokens:
                if tok in title_l:
                    score += 3.0
                if tok in tags_l:
                    score += 2.5
                if tok in group_l:
                    score += 1.5
                if tok in plain_l:
                    score += 1.0 + min(2.0, len(tok) * 0.2)
            if score > 0:
                if entry.get('pinned'):
                    score += 0.3
                scored.append({
                    'score': score,
                    'group': group,
                    'index': idx,
                    'preview': get_entry_preview(entry, 40),
                    'plain': plain,
                    'tags': tags,
                })

    scored.sort(key=lambda item: item['score'], reverse=True)
    return scored[:top_k]


def build_chat_messages(query, recalled_entries, system_prompt=''):
    """构造发送给 OpenAI 兼容 /chat/completions 的 messages 数组。"""
    sys_text = (system_prompt or '').strip() or DEFAULT_SYSTEM_PROMPT
    if recalled_entries:
        refs = []
        for idx, item in enumerate(recalled_entries, start=1):
            tags_str = f"（标签: {', '.join(item['tags'])}）" if item.get('tags') else ''
            refs.append(f"{idx}. [{item['group']}] {item['plain']}{tags_str}")
        ref_block = '\n'.join(refs)
    else:
        ref_block = '（暂无直接匹配的话术，请结合通用客服礼貌用语作答并提示人工核对）'

    user_text = (
        f'【本地话术库参考】\n{ref_block}\n\n'
        f'【客户问题】\n{(query or "").strip()}'
    )
    return [
        {'role': 'system', 'content': sys_text},
        {'role': 'user', 'content': user_text},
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

    def run(self):
        reply, err = request_ai_reply(
            self.base_url, self.api_key, self.model, self.messages,
        )
        self.finished_reply.emit(reply, err)
