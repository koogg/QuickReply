"""共用的正文提取、检索、拼音缓存、排序与匹配预览。"""
import re
from functools import lru_cache

from PyQt6.QtGui import QTextDocumentFragment

try:
    from pypinyin import lazy_pinyin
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
        if text.isascii():
            lower = text.lower()
            return lower, lower
        # 非汉字逐字符保留，取首字母时不会截断英文、订单号和标点。
        syllables = lazy_pinyin(text, errors=list)
        return ''.join(part[:1] for part in syllables).lower(), ''.join(syllables).lower()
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


@lru_cache(maxsize=32768)
def _cached_variants(convert, text):
    return convert(text)


def pinyin_fields(plain, title, tags):
    """以内容为键，跨话术共享拼音。长文本仅用于本轮匹配。"""
    for text in (title.strip(), *tags, plain):
        if text:
            yield _cached_variants(get_pinyin_variants, text) if len(text) <= 2048 else get_pinyin_variants(text)


def split_search_terms(term):
    """按空白拆分搜索词并去重，返回小写关键词列表。"""
    if not term or not isinstance(term, str):
        return []
    seen = []
    for part in term.strip().lower().split():
        if part and part not in seen:
            seen.append(part)
    return seen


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
    return matches_fields(plain, entry.get('title', ''), tuple(entry.get('tags', ())), tokens)


def matches_fields(plain, title, tags, tokens):
    fields = _search_fields if len(plain) <= 2048 else _search_fields.__wrapped__
    lower, title_lower, tag_str = fields(plain, title, tags)
    missing = []
    for token in tokens:
        if token in lower or token in title_lower or token in tag_str:
            continue
        if not PINYIN_AVAILABLE or not token.isascii():
            return False
        missing.append(token)
    if not missing:
        return True
    for initials, full in pinyin_fields(plain, title, tags):
        missing = [t for t in missing if t not in initials and t not in full]
        if not missing:
            return True
    return False


def iter_matching_entries(data, groups, query, *, favorites_only=False, defer_preview=False):
    """按分组顺序筛选，常用话术按置顶、次数、最近使用排序。"""
    tokens = split_search_terms(query)

    def matches():
        for group in groups:
            for index, entry in enumerate(data.get(group, ())):
                if favorites_only and not (entry.get('pinned') or entry.get('use_count', 0) > 0):
                    continue
                plain = None if defer_preview and not tokens else extract_preview(entry.get('html_content', ''))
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
