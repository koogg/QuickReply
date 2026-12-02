"""单条话术快捷键收集与冲突检测。"""

from utils import get_entry_preview


def normalize_hotkey(hotkey_str):
    """规范化热键文本。"""
    if not isinstance(hotkey_str, str):
        return ''
    return hotkey_str.strip().lower()


def collect_entry_hotkeys(data, group_order):
    """收集所有绑定了快捷键的话术，按热键分组返回有序列表。"""
    mapping = {}
    if not isinstance(data, dict):
        return mapping
    for group in group_order or []:
        for idx, entry in enumerate(data.get(group, [])):
            if not isinstance(entry, dict):
                continue
            hk = normalize_hotkey(entry.get('hotkey', ''))
            if hk:
                mapping.setdefault(hk, []).append((group, idx, entry))
    return mapping


def find_hotkey_conflicts(hotkey_str, settings, data, group_order,
                          *, exclude_group=None, exclude_index=None):
    """检测热键是否与系统热键或其它话术冲突。

    返回值:
        ('system', 冲突说明) | ('shared', [(group, idx, preview), ...]) | (None, None)
    """
    hk = normalize_hotkey(hotkey_str)
    if not hk:
        return None, None
    settings = settings or {}
    if settings.get('trigger_type') == 'keyboard':
        if normalize_hotkey(settings.get('trigger_key', '')) == hk:
            return 'system', '与全局呼出热键冲突'
    if normalize_hotkey(settings.get('dock_hotkey', '')) == hk:
        return 'system', '与吸附开关热键冲突'

    shared = []
    for group, idx, entry in collect_entry_hotkeys(data, group_order).get(hk, []):
        if group == exclude_group and idx == exclude_index:
            continue
        shared.append((group, idx, get_entry_preview(entry, 24)))
    if shared:
        return 'shared', shared
    return None, None
