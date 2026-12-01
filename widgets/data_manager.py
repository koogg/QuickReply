import shutil
import os
import re
import tempfile
from datetime import datetime, time, timedelta
from html import unescape
from pathlib import Path

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox, QFileDialog

from config import (
    DATA_FILE, BACKUP_DIR, BACKUP_KEEP_DEFAULT, BACKUP_TIME_DEFAULT,
    MEDIA_BASE_DIR, TRASH_DIR,
)
from services.data_store import (
    DataValidationError, IMPORT_CONFLICT_APPEND, IMPORT_CONFLICT_REPLACE,
    atomic_write_json, build_document, load_json_document,
    merge_imported_groups, rotate_backups,
)
from services.media_paths import MEDIA_SUBDIRECTORIES, resolve_media_path
from utils import logger


MEDIA_REFERENCE_RE = re.compile(
    r'''\b(?:src|href)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>]+))''',
    re.IGNORECASE,
)


class DataManagerMixin:
    """数据持久化、备份调度、导入导出、文件清理。

    所有方法通过 self 访问主窗口的 data / group_order / settings，
    由 KefuHelperApp 继承混入。
    """

    # ---- 数据加载 / 保存 -----------------------------------------------

    def load_data(self):
        self._data_write_blocked = False
        path = self._data_file_path()
        self.data, self.group_order, self.settings = {}, [], {}
        if path:
            try:
                obj = load_json_document(path)
                self.data = obj['data']
                self.group_order = obj['group_order']
                self.settings = obj['settings']
            except Exception as e:
                self._data_write_blocked = True
                QMessageBox.warning(self, '数据加载失败', str(e))
        for entries in self.data.values():
            for entry in entries:
                entry.pop('_pinyin', None)
        self.refresh_group_list()

    @staticmethod
    def _data_file_path():
        for name in (DATA_FILE, 'Data.json', 'date.json'):
            if os.path.exists(name):
                return name
        return None

    def save_data(self):
        return self._save_document(self.data, self.group_order, self.settings)

    def _save_document(self, data, group_order, settings):
        if getattr(self, '_data_write_blocked', False):
            QMessageBox.warning(
                self, '数据保存已阻止',
                '原数据文件加载失败。为避免覆盖原文件，请先导入一份有效数据。'
            )
            return False

        try:
            document = build_document(data, group_order, settings)
            atomic_write_json(DATA_FILE, document)
            return True
        except Exception as e:
            QMessageBox.warning(self, '数据保存失败', str(e))
            return False

    # ---- 备份 ---------------------------------------------------------

    def _apply_backup_schedule(self):
        """根据 settings 启停每日定时备份。"""
        if self._backup_timer is not None:
            try:
                self._backup_timer.stop()
                self._backup_timer.deleteLater()
            except Exception:
                pass
            self._backup_timer = None

        if not self.settings.get('backup_enabled', False):
            return

        self._backup_next_time = self._compute_next_backup_time()
        timer = QTimer(self)
        timer.timeout.connect(self._check_scheduled_backup)
        timer.start(60_000)
        self._backup_timer = timer

    def _compute_next_backup_time(self):
        target = time.fromisoformat(self.settings.get('backup_time', BACKUP_TIME_DEFAULT))
        now = datetime.now()
        candidate = datetime.combine(now.date(), target)
        if candidate <= now:
            candidate = candidate + timedelta(days=1)
        return candidate

    def _check_scheduled_backup(self):
        nxt = getattr(self, '_backup_next_time', None)
        if nxt is None:
            return
        if datetime.now() < nxt:
            return
        self._do_scheduled_backup()
        self._backup_next_time = self._compute_next_backup_time()

    def _do_scheduled_backup(self):
        if getattr(self, '_data_write_blocked', False) or not os.path.exists(DATA_FILE):
            return
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_path = os.path.join(BACKUP_DIR, f'Date_backup_{timestamp}.json')
        try:
            os.makedirs(BACKUP_DIR, exist_ok=True)
            shutil.copy2(DATA_FILE, backup_path)
            rotate_backups(BACKUP_DIR, self.settings.get('backup_keep', BACKUP_KEEP_DEFAULT))
            logger.info('定时备份完成: %s', backup_path)
        except OSError as e:
            logger.error('定时备份失败: %s', e)

    # ---- 导入 / 导出 --------------------------------------------------

    def export_data(self):
        path, _ = QFileDialog.getSaveFileName(
            self, '导出数据', '', 'JSON文件 (*.json)')
        if path:
            try:
                shutil.copy2(DATA_FILE, path)
                QMessageBox.information(self, '导出成功', f'数据已导出到 {path}')
            except Exception as e:
                QMessageBox.warning(self, '导出失败', str(e))

    def import_data(self):
        path, _ = QFileDialog.getOpenFileName(
            self, '导入数据', '', 'JSON文件 (*.json)')
        if path:
            try:
                obj = load_json_document(path)
                imported_data = obj.get('data', {})
                imported_order = obj.get('group_order', [])
                conflicts = [
                    name for name in imported_data if name in self.data
                ]
                conflict_strategy = None
                if conflicts:
                    conflict_strategy = self._ask_import_conflict_strategy(
                        conflicts
                    )
                    if conflict_strategy is None:
                        return

                previous_data = self.data
                previous_group_order = self.group_order
                previous_settings = self.settings
                previous_write_blocked = getattr(
                    self, '_data_write_blocked', False
                )
                new_settings = dict(self.settings)
                self.data, self.group_order, _ = merge_imported_groups(
                    self.data,
                    self.group_order,
                    imported_data,
                    imported_order,
                    conflict_strategy,
                )
                imported_settings = obj.get('settings', {})
                runtime_keys = {
                    'trigger_type', 'trigger_key', 'double_key',
                    'dock_enabled', 'dock_position', 'dock_width', 'dock_hotkey',
                    'floating_search_enabled', 'startup_enabled',
                    'backup_enabled', 'backup_time', 'backup_keep',
                    'window_geometry',
                }
                for k, v in imported_settings.items():
                    if k not in runtime_keys:
                        new_settings[k] = v
                self.settings = new_settings
                self._data_write_blocked = False
                if not self.save_data():
                    self.data = previous_data
                    self.group_order = previous_group_order
                    self.settings = previous_settings
                    self._data_write_blocked = previous_write_blocked
                    return
                self.refresh_group_list()
                self.refresh_entry_list()
                new_group_count = len(imported_data) - len(conflicts)
                if conflicts:
                    action = (
                        '替换' if conflict_strategy == IMPORT_CONFLICT_REPLACE
                        else '追加'
                    )
                    detail = (
                        f'新增 {new_group_count} 个分组，'
                        f'{action} {len(conflicts)} 个同名分组。'
                    )
                else:
                    detail = f'已新增 {new_group_count} 个分组。'
                QMessageBox.information(
                    self, '导入成功', f'数据已导入。{detail}'
                )
            except Exception as e:
                QMessageBox.warning(self, '导入失败', str(e))

    def _ask_import_conflict_strategy(self, conflicts):
        names = '\n'.join(f'• {name}' for name in conflicts[:10])
        if len(conflicts) > 10:
            names += f'\n• ……等共 {len(conflicts)} 个分组'

        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setWindowTitle('发现同名分组')
        dialog.setText(
            f'导入文件中有 {len(conflicts)} 个同名分组：\n\n{names}\n\n'
            '请选择这些分组的处理方式。'
        )
        replace_button = dialog.addButton(
            '替换同名分组', QMessageBox.ButtonRole.AcceptRole
        )
        append_button = dialog.addButton(
            '追加到同名分组', QMessageBox.ButtonRole.ActionRole
        )
        dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.exec()
        if dialog.clickedButton() is replace_button:
            return IMPORT_CONFLICT_REPLACE
        if dialog.clickedButton() is append_button:
            return IMPORT_CONFLICT_APPEND
        return None

    # ---- 文件清理 -----------------------------------------------------

    def _clean_unused_files(self):
        try:
            base = self._local_directory(MEDIA_BASE_DIR)
            referenced = self._referenced_media(base)
            unused = []
            total_size = 0
            for name in sorted(MEDIA_SUBDIRECTORIES):
                folder = base / name
                if not folder.is_dir() or folder.resolve() != folder:
                    continue
                for file in sorted(folder.iterdir()):
                    if file not in referenced and file.is_file() and file.resolve() == file:
                        total_size += file.stat().st_size
                        unused.append(file)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, '无法清理附件', str(e))
            return

        if not unused:
            QMessageBox.information(self, '清理完成', '没有发现未使用的文件。')
            return

        msg = (
            f'发现 {len(unused)} 个未引用的文件，共 {self._format_size(total_size)}。\n'
            f'文件将移到 "{TRASH_DIR}/" 下的独立目录，可按相对路径移回恢复。\n\n'
        )
        msg += '\n'.join(f'  {path.relative_to(base)}' for path in unused[:20])
        if len(unused) > 20:
            msg += f'\n  ... 等共 {len(unused)} 个文件'

        confirm = QMessageBox.question(
            self, '清理文件', msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        try:
            referenced = self._referenced_media(base)
            trash = self._local_directory(TRASH_DIR)
            trash.mkdir(exist_ok=True)
            batch = Path(tempfile.mkdtemp(prefix='清理_', dir=trash))
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, '无法清理附件', str(e))
            return

        cleaned = 0
        for file in unused:
            try:
                if file in referenced or not file.is_file() or file.resolve() != file:
                    continue
                destination = batch / file.relative_to(base)
                destination.parent.mkdir(exist_ok=True)
                file.rename(destination)
                cleaned += 1
            except OSError as e:
                logger.error('移动到回收区失败: %s (%s)', file, e)
        QMessageBox.information(
            self, '清理完成',
            f'已移动 {cleaned} 个文件到 "{batch}"，其余 {len(unused) - cleaned} 个未移动。',
        )

    @staticmethod
    def _local_directory(directory):
        path = Path(directory).absolute()
        resolved = path.resolve()
        if resolved != path.parent.resolve() / path.name:
            raise ValueError(f'目录指向其他位置：{path}')
        return resolved

    def _referenced_media(self, base):
        if getattr(self, '_data_write_blocked', False):
            raise DataValidationError('原数据加载失败。请先恢复有效数据，再清理附件。')
        path = self._data_file_path()
        saved_data = load_json_document(path)['data'] if path else {}
        referenced = set()
        for data in (saved_data, self.data):
            for entries in data.values():
                for entry in entries:
                    for match in MEDIA_REFERENCE_RE.finditer(entry.get('html_content', '')):
                        value = unescape(next(filter(None, match.groups()), ''))
                        candidate = resolve_media_path(base, value, must_exist=True)
                        if candidate:
                            referenced.add(Path(candidate))
        return referenced

    @staticmethod
    def _format_size(size):
        for unit in ('B', 'KB', 'MB', 'GB'):
            if size < 1024:
                return f'{size:.1f} {unit}'
            size /= 1024
        return f'{size:.1f} TB'
