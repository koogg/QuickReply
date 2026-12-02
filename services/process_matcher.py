"""Windows 前台进程名识别与吸附过滤规则。"""

import ctypes
import os
from ctypes import wintypes

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def normalize_process_list(raw):
    """将进程名列表或分隔文本规范化为去重的小写进程名列表。"""
    if not raw:
        return []
    if isinstance(raw, str):
        tokens = raw.replace(';', ',').replace('\n', ',').split(',')
    elif isinstance(raw, (list, tuple, set)):
        tokens = [str(item) for item in raw]
    else:
        return []
    result = []
    for token in tokens:
        name = os.path.basename(token.strip()).lower()
        if name and name not in result:
            result.append(name)
    return result


def matches_process_filter(process_name, mode, targets):
    """判断给定进程名是否满足吸附过滤模式（all / whitelist / blacklist）。"""
    mode = (mode or 'all').lower()
    if mode == 'all':
        return True
    normalized_targets = normalize_process_list(targets)
    proc = os.path.basename((process_name or '').strip()).lower()
    proc_stem = os.path.splitext(proc)[0] if proc else ''

    matched = False
    if proc:
        for target in normalized_targets:
            target_stem = os.path.splitext(target)[0]
            if proc == target or ('.' not in target and proc_stem == target_stem):
                matched = True
                break

    if mode == 'whitelist':
        return bool(normalized_targets) and matched
    if mode == 'blacklist':
        return not matched
    return True


def get_window_process_name(hwnd):
    """根据窗口句柄获取所属进程的可执行文件名（小写），失败返回空字符串。"""
    if not hwnd:
        return ''
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ''
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return ''
        try:
            buf_len = wintypes.DWORD(512)
            buf = ctypes.create_unicode_buffer(buf_len.value)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                return os.path.basename(buf.value).lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ''
    return ''
