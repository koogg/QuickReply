"""当前 Windows 用户登录时启动 QuickReply。"""
import os
import sys
import winreg


def configure_startup(enabled):
    key_path = r'Software\Microsoft\Windows\CurrentVersion\Run'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            command = f'"{sys.executable}"'
            if not getattr(sys, 'frozen', False):
                command += f' "{os.path.abspath(sys.argv[0])}"'
            winreg.SetValueEx(key, 'QuickReply', 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, 'QuickReply')
            except FileNotFoundError:
                pass
