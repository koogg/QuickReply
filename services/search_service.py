"""共用的正文提取、检索、拼音缓存、排序与匹配预览。"""
import re
from functools import lru_cache

from PyQt6.QtGui import QTextDocumentFragment

try:
    from pypinyin import lazy_pinyin, Style
    PINYIN_AVAILABLE = True
except ImportError:
    PINYIN_AVAILABLE = False


def extract_preview(html_content, max_len=None):
    if not html_content:
        return ''
    # 大段富文本可能含有内嵌图片，不把它们留在运行时缓存中。
    plain = _cached_plain_text(html_content) if len(html_content) <= 8192 else _plain_text(html_content)
    return plain if max_len is None else truncate_preview(plain, max_len)


_HTML_TAG_ATTRIBUTES = r"""(?:[^"'<>]|"[^"]*"|'[^']*')*"""
_LEGACY_REPLY_MARKER = re.compile(
    rf"<!--.*?-->|<a\b{_HTML_TAG_ATTRIBUTES}>.*?</a\s*>|<{_HTML_TAG_ATTRIBUTES}>|(\[分段\])",
    re.IGNORECASE | re.DOTALL,
)


def normalize_legacy_reply_breaks(html):
    """将旧话术正文中的分段标记转换为换行，保留标签属性和链接。"""
    if '[分段]' not in html:
        return html
    return _LEGACY_REPLY_MARKER.sub(lambda match: '<br />' if match[1] else match[0], html)


def _plain_text(html_content):
    text = QTextDocumentFragment.fromHtml(normalize_legacy_reply_breaks(html_content)).toPlainText()
    return text.replace('\n', ' ').replace('\r', '')


_cached_plain_text = lru_cache(maxsize=12000)(_plain_text)


def truncate_preview(text, max_len):
    if len(text) > max_len:
        return text[:max_len] + '...'
    return text


def get_pinyin_variants(text):
    if not PINYIN_AVAILABLE or not text:
        return '', ''
    try:
        first_letters = lazy_pinyin(text, style=Style.FIRST_LETTER)
        shoupin = ''.join(first_letters).lower()
        full_pinyin = lazy_pinyin(text)
        quanpin = ''.join(full_pinyin).lower()
        return shoupin, quanpin
    except Exception:
        return '', ''


def get_entry_preview(entry, max_len=None, *, plain=None):
    """优先返回话术标题，无标题时提取 HTML 正文预览。"""
    if isinstance(entry, dict):
        title = entry.get('title', '')
        if isinstance(title, str) and title.strip():
            text = title.strip()
            return text if max_len is None else truncate_preview(text, max_len)
        html = entry.get('html_content', '')
    else:
        html = ''
    if plain is None:
        plain = extract_preview(html)
    return plain if max_len is None else truncate_preview(plain, max_len)


def get_entry_pinyin_cache(entry, *, plain=None):
    """缓存话术 entry 的标题 / 全文 / 标签拼音，避免每次搜索都重算。
    缓存写入到 entry['_pinyin']，须由 save_data 在落盘前剔除。"""
    cache = entry.get('_pinyin')
    if cache is not None and 'title' in cache:
        return cache
    cache = {'sp': '', 'qp': '', 'title': ('', ''), 'tags': []}
    if PINYIN_AVAILABLE:
        if plain is None:
            plain = extract_preview(entry.get('html_content', ''))
        sp, qp = get_pinyin_variants(plain)
        cache['sp'] = sp
        cache['qp'] = qp
        title = entry.get('title', '')
        if isinstance(title, str) and title.strip():
            cache['title'] = get_pinyin_variants(title.strip())
        for tag in entry.get('tags', []):
            ts, tq = get_pinyin_variants(tag)
            cache['tags'].append((ts, tq))
    entry['_pinyin'] = cache
    return cache


def invalidate_entry_pinyin_cache(entry):
    """在 entry 内容 / 标题 / 标签发生变更后调用，使拼音缓存失效。"""
    if isinstance(entry, dict):
        entry.pop('_pinyin', None)


def split_search_terms(term):
    """按空白拆分搜索词并去重，返回小写关键词列表。"""
    if not term or not isinstance(term, str):
        return []
    seen = []
    for part in term.strip().lower().split():
        if part and part not in seen:
            seen.append(part)
    return seen


def _token_matches_entry(token, lower, title_lower, tag_str, cache):
    if token in lower or token in title_lower or token in tag_str:
        return True
    if cache is None:
        return False
    if token in cache['sp'] or token in cache['qp']:
        return True
    ts_title, tq_title = cache.get('title', ('', ''))
    if token in ts_title or token in tq_title:
        return True
    for ts, tq in cache['tags']:
        if token in ts or token in tq:
            return True
    return False


def entry_matches(entry, term, *, plain=None):
    """判断 entry 是否匹配全部搜索关键词（含标题、正文、标签及拼音）。"""
    return _matches_tokens(entry, split_search_terms(term), plain)


@lru_cache(maxsize=12000)
def _search_fields(plain, title, tags):
    return plain.lower(), title.lower(), ' '.join(tags).lower()


def _matches_tokens(entry, tokens, plain):
    if not tokens:
        return True
    if plain is None:
        plain = extract_preview(entry.get('html_content', ''))
    title = entry.get('title', '') or ''
    fields = _search_fields if len(plain) <= 2048 else _search_fields.__wrapped__
    lower, title_lower, tag_str = fields(plain, title, tuple(entry.get('tags', ())))
    cache = None
    for token in tokens:
        if _token_matches_entry(token, lower, title_lower, tag_str, None):
            continue
        if not PINYIN_AVAILABLE or not token.isascii():
            return False
        if cache is None:
            cache = get_entry_pinyin_cache(entry, plain=plain)
        if not _token_matches_entry(token, lower, title_lower, tag_str, cache):
            return False
    return True


def iter_matching_entries(data, groups, query, *, favorites_only=False):
    """按分组顺序筛选，常用话术按置顶、次数、最近使用排序。"""
    tokens = split_search_terms(query)

    def matches():
        for group in groups:
            for index, entry in enumerate(data.get(group, ())):
                if favorites_only and not (entry.get('pinned') or entry.get('use_count', 0) > 0):
                    continue
                plain = extract_preview(entry.get('html_content', ''))
                if _matches_tokens(entry, tokens, plain):
                    yield group, index, entry, plain

    if not favorites_only:
        yield from matches()
        return

    def usage_order(match):
        entry = match[2]
        return bool(entry.get('pinned')), int(entry.get('use_count', 0) or 0), entry.get('last_used_at', '')

    yield from sorted(matches(), key=usage_order, reverse=True)


def search_match_excerpt(plain, preview, terms):
    """补充标题或预览未显示的正文命中位置，优先保留关键词。"""
    if not terms or not plain:
        return ''
    lower = plain.lower()
    visible = preview.lower()
    for term in terms:
        if not term or term in visible:
            continue
        pos = lower.find(term)
        if pos >= 0:
            start = max(0, pos - 5)
            end = min(len(plain), pos + len(term) + 18)
            return ('…' if start else '') + plain[start:end] + ('…' if end < len(plain) else '')
    return ''


def make_entry_label(preview, group_name, tags, *, show_group=False):
    """统一构造话术列表/菜单项的展示文本。"""
    label = f'[{group_name}] {preview}' if show_group and group_name else preview
    if tags:
        label += f'  #{", ".join(tags)}'
    return label
