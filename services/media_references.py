"""备份、清理与发送共用的媒体属性解析。"""
import re
from html import unescape

from services.media_paths import MEDIA_SUBDIRECTORIES

VALUE = r"""(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))"""
MEDIA_REFERENCE_RE = re.compile(r'(?<![\w-])(?:src|href)\s*=\s*' + VALUE, re.I)
PASTE_MEDIA_RE = re.compile(
    r"""<a\b(?:[^>"']|"[^"]*"|'[^']*')*?\s+href\s*=\s*""" + VALUE +
    r"""(?:[^>"']|"[^"]*"|'[^']*')*>.*?</a\s*>"""
    r"""|<img\b(?:[^>"']|"[^"]*"|'[^']*')*?\s+src\s*=\s*""" + VALUE +
    r"""(?:[^>"']|"[^"]*"|'[^']*')*>""", re.I | re.S,
)


def media_value(match):
    return unescape(next((v for v in match.groups() if v is not None), '')).replace('\\', '/')


def is_media_reference(value):
    return value.partition('/')[0].lower() in MEDIA_SUBDIRECTORIES
