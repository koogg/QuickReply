"""一键打包脚本。

用法：
    python build.py            # 清理后构建 onedir 产物
    python build.py --clean    # 仅清理 build/ dist/ 缓存

产物在 dist/QuickReply/，整个目录可直接复制走作为完整应用。
"""

import argparse
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.abspath(__file__))
SPEC = os.path.join(ROOT, 'QuickReply.spec')
DIST = os.path.join(ROOT, 'dist', 'QuickReply')
BUILD = os.path.join(ROOT, 'build')


def _die(msg):
    print(f'[build] {msg}', file=sys.stderr)
    sys.exit(1)


def _venv_python():
    venv_py = os.path.join(ROOT, '.venv', 'Scripts', 'python.exe')
    return venv_py if os.path.exists(venv_py) else sys.executable


def _run(cmd):
    print(f'[build] > {" ".join(cmd)}')
    subprocess.check_call(cmd, cwd=ROOT)


def check_prerequisites():
    for path in (SPEC, os.path.join(ROOT, 'icon.ico')):
        if not os.path.isfile(path):
            _die(f'找不到构建文件 {path}')
    py = _venv_python()
    try:
        subprocess.check_call([py, '-c', 'import PyInstaller'])
    except subprocess.CalledProcessError:
        print('[build] 未检测到 PyInstaller，正在安装…')
        _run([py, '-m', 'pip', 'install', 'pyinstaller'])
    return py


def clean():
    root = Path(ROOT)
    for d in (BUILD, DIST):
        path = Path(d)
        if path.resolve() != root.resolve() / path.relative_to(root):
            _die(f'构建目录指向其他位置：{path}')
        if os.path.exists(d):
            print(f'[build] 清理 {d}')
            shutil.rmtree(d)


def build():
    py = check_prerequisites()
    clean()
    _run([py, '-m', 'PyInstaller', SPEC, '--noconfirm',
          '--distpath', os.path.join(ROOT, 'dist'),
          '--workpath', BUILD])
    if not os.path.isfile(os.path.join(DIST, 'QuickReply.exe')):
        _die('构建完成但未找到 QuickReply.exe，请检查日志。')
    shutil.copy2(os.path.join(ROOT, 'icon.ico'), DIST)
    total = 0
    for dirpath, _, files in os.walk(DIST):
        for f in files:
            total += os.path.getsize(os.path.join(dirpath, f))
    print(f'[build] OK  产物: {DIST}')
    print(f'[build] 总大小: {total/1024/1024:.1f} MB')


def main():
    # 构建日志被 CI 或脚本重定向时，输出编码可能无法表示中文。
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors='backslashreplace')
    ap = argparse.ArgumentParser()
    ap.add_argument('--clean', action='store_true', help='仅清理，不构建')
    args = ap.parse_args()
    if args.clean:
        clean()
        return
    build()


if __name__ == '__main__':
    main()
