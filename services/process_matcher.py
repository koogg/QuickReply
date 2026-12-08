"""Windows 前台进程名识别与吸附过滤规则。"""

import ctypes
import os
from ctypes import wintypes

from services.window_filters import is_shell_surface_window, is_visible_window

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

DEFAULT_DOCK_PROCESSES = (
    'weixin.exe', 'wechat.exe', 'wxwork.exe', 'qq.exe', 'tim.exe', 'dingding.exe',
    'aliworkbench.exe', 'pddworkbench.exe', 'jmworkstation.exe', '千帆客服工作台.exe',
    '抖店工作台.exe', '飞鸽客服工作台.exe', '闲管家-闲鱼客服聊天.exe', 'dingtalk.exe',
)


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


def dock_targets(settings):
    """将旧白名单迁入自定义应用。旧排除名单不能作为允许名单使用。"""
    mode = settings.get('dock_filter_mode')
    if mode == 'blacklist':
        return 'all', []
    targets = settings.get('dock_target_processes', DEFAULT_DOCK_PROCESSES)
    return ('custom' if mode in ('custom', 'whitelist') else 'all',
            normalize_process_list(targets))


def matches_process_filter(process_name, mode, targets):
    """判断给定进程名是否满足吸附目标。"""
    if mode != 'custom':
        return True
    normalized_targets = normalize_process_list(targets)
    proc = os.path.basename((process_name or '').strip()).lower()
    proc_stem = os.path.splitext(proc)[0] if proc else ''

    return any(proc == target or ('.' not in target and proc_stem == target)
               for target in normalized_targets)


def list_open_apps(win32gui, win32process):
    """列出用户可见的外部应用，同一进程只出现一次。"""
    apps = {}

    def collect(hwnd, _):
        try:
            if (not is_visible_window(hwnd, win32gui) or is_shell_surface_window(hwnd, win32gui)
                    or win32process.GetWindowThreadProcessId(hwnd)[1] == os.getpid()):
                return True
            title = win32gui.GetWindowText(hwnd).strip()
            process = get_window_process_name(hwnd)
            if title and process:
                apps.setdefault(process, title)
        except (OSError, win32gui.error):
            pass
        return True

    win32gui.EnumWindows(collect, None)
    return apps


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
