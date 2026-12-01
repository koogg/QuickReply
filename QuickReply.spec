# -*- mode: python ; coding: utf-8 -*-

import re
import runpy
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable,
    VarFileInfo, VarStruct, VSVersionInfo,
)


app_config = runpy.run_path(str(Path(SPECPATH) / 'config.py'))
app_version = app_config['APP_VERSION']
if not re.fullmatch(r'(?:[0-9]{1,5}\.){2}[0-9]{1,5}', app_version):
    raise ValueError('APP_VERSION 必须使用 主版本.次版本.修订号 格式')
version_numbers = (*map(int, app_version.split('.')), 0)
if max(version_numbers) > 65535:
    raise ValueError('APP_VERSION 的每段数字必须在 0–65535 之间')

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=version_numbers, prodvers=version_numbers),
    kids=[
        StringFileInfo([StringTable('080404b0', [
            StringStruct('FileDescription', app_config['APP_NAME']),
            StringStruct('FileVersion', f'{app_version}.0'),
            StringStruct('OriginalFilename', 'QuickReply.exe'),
            StringStruct('ProductName', app_config['APP_NAME']),
            StringStruct('ProductVersion', app_version),
        ])]),
        VarFileInfo([VarStruct('Translation', [0x0804, 1200])]),
    ],
)


a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='QuickReply',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon.ico'],
    version=version_info,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='QuickReply',
)
