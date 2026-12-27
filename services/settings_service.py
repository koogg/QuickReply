"""归一化已存在的设置，保留未知字段和缺省值的语义。"""
from datetime import date, time
from urllib.parse import urlsplit

from config import (
    BACKUP_KEEP_DEFAULT, BACKUP_KEEP_MAX, BACKUP_KEEP_MIN, BACKUP_TIME_DEFAULT,
    SETTINGS_DOCK_HEIGHT_MIN, SETTINGS_DOCK_HEIGHT_MAX, SETTINGS_DOCK_WIDTH_DEFAULT,
    SETTINGS_DOCK_WIDTH_MIN, SETTINGS_DOCK_WIDTH_MAX, SETTINGS_DOCK_POSITION_DEFAULT,
)
from services.process_matcher import dock_targets

SETTING_GROUPS = {
    'hotkey': ('trigger_type', 'trigger_key', 'double_key'),
    'dock': ('dock_enabled', 'dock_position', 'dock_width', 'floating_search_enabled',
             'dock_filter_mode', 'dock_target_processes', 'dock_height', 'dock_group_filter'),
    'startup': ('startup_enabled',),
    'backup': ('backup_enabled', 'backup_time', 'backup_keep'),
    'appearance': ('theme', 'list_font_size'),
}


def changed_groups(old, new):
    return {group for group, keys in SETTING_GROUPS.items()
            if any(old.get(key) != new.get(key) for key in keys)}


def valid_ai_url(value):
    if not isinstance(value, str) or any(ch.isspace() for ch in value):
        return False
    try:
        parts = urlsplit(value)
        return bool(parts.scheme in ('http', 'https') and parts.hostname
                    and parts.username is None and not parts.fragment
                    and parts.port != 0)
    except ValueError:
        return False


def _valid_day(key):
    try:
        return date.fromisoformat(key).isoformat() == key
    except (ValueError, TypeError):
        return False


def _normalize_backup_settings(settings):
    if 'backup_enabled' in settings and not isinstance(settings['backup_enabled'], bool):
        settings['backup_enabled'] = False
    if 'backup_time' in settings:
        try:
            hour, minute = map(int, settings['backup_time'].split(':'))
            settings['backup_time'] = time(hour, minute).isoformat(timespec='minutes')
        except (AttributeError, ValueError, OverflowError):
            settings['backup_time'] = BACKUP_TIME_DEFAULT
    if 'backup_keep' in settings:
        keep = settings['backup_keep']
        try:
            keep = int(keep) if type(keep) in (int, str) else BACKUP_KEEP_DEFAULT
        except ValueError:
            keep = BACKUP_KEEP_DEFAULT
        settings['backup_keep'] = min(BACKUP_KEEP_MAX, max(BACKUP_KEEP_MIN, keep))


def normalize_settings(raw):
    settings = dict(raw)
    _normalize_backup_settings(settings)
    if 'dock_filter_mode' in settings:
        settings['dock_filter_mode'], settings['dock_target_processes'] = dock_targets(settings)
    for key, choices in (
        ('theme', ('light', 'dark', 'lavender', 'teal', 'amber', 'berry')),
        ('trigger_type', ('double_press', 'keyboard', 'mouse')),
        ('double_key', ('<ctrl_r>', '<ctrl>', '<alt>', '<alt_r>', '<shift>', '<shift_r>')),
        ('send_mode', ('paste_only', 'paste_and_enter')),
        ('dock_position', (SETTINGS_DOCK_POSITION_DEFAULT, '底部')),
    ):
        if key in settings and settings[key] not in choices:
            settings[key] = choices[0]
    for key in ('ai_enabled', 'startup_enabled', 'dock_enabled', 'restore_clipboard_after_paste',
                'floating_search_enabled'):
        if key in settings and type(settings[key]) is not bool:
            settings[key] = False
    for key in ('trigger_key', 'dock_group_filter', 'window_geometry', 'ai_model', 'ai_system_prompt'):
        if key in settings and not isinstance(settings[key], str):
            settings[key] = ''
    for key, low, high, default in (
        ('list_font_size', 9, 16, 9),
        ('dock_width', SETTINGS_DOCK_WIDTH_MIN, SETTINGS_DOCK_WIDTH_MAX, SETTINGS_DOCK_WIDTH_DEFAULT),
        ('dock_height', SETTINGS_DOCK_HEIGHT_MIN, SETTINGS_DOCK_HEIGHT_MAX, None),
    ):
        if key not in settings:
            continue
        value = settings[key]
        if key == 'list_font_size' and isinstance(value, str) and value.strip().isdecimal():
            value = int(value) if len(value.strip()) <= 3 else default
        if type(value) is int and value > 0:
            settings[key] = min(high, max(low, value))
        elif default is None:
            del settings[key]  # 未设置高度时按目标窗口跟随
        else:
            settings[key] = default
    if 'usage_daily' in settings:
        daily = settings['usage_daily']
        settings['usage_daily'] = {
            day: count for day, count in daily.items()
            if _valid_day(day) and type(count) is int and count >= 0
        } if isinstance(daily, dict) else {}
    if 'ai_base_url' in settings:
        url = settings['ai_base_url']
        if not isinstance(url, str) or (url.strip() and not valid_ai_url(url.strip())):
            # 不把错误地址静默改为其他提供商并继续发送。
            settings['ai_enabled'] = False
            if not isinstance(url, str):
                settings['ai_base_url'] = ''
        else:
            settings['ai_base_url'] = url.strip()
    return settings
