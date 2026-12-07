"""从已打开的窗口中选择新的吸附目标。"""

import win32gui
import win32process
from PyQt6.QtWidgets import QInputDialog, QMessageBox

from services.process_matcher import list_open_apps, matches_process_filter


def choose_open_app(parent, targets, preferred=''):
    try:
        apps = list_open_apps(win32gui, win32process)
    except (OSError, win32gui.error) as error:
        QMessageBox.warning(parent, '无法读取应用窗口', str(error))
        return None
    processes = sorted((process for process in apps if not matches_process_filter(process, 'custom', targets)),
                       key=lambda process: (process != preferred, apps[process].casefold()))
    if not processes:
        QMessageBox.information(parent, '加入自定义应用', '没有可添加的应用。请先打开要吸附的应用再试。')
        return None
    labels = [f'{apps[process]}（{process}）' for process in processes]
    selected, accepted = QInputDialog.getItem(parent, '加入自定义应用', '选择要添加的应用', labels, 0, False)
    return processes[labels.index(selected)] if accepted else None
