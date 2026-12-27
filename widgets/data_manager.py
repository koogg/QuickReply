import os
from contextlib import ExitStack
from copy import deepcopy
import tempfile
from datetime import datetime, time, timedelta
from pathlib import Path

from PyQt6.QtCore import QTimer, QThread
from PyQt6.QtWidgets import (
    QProgressDialog, QWidget, QMessageBox, QFileDialog, QDialog, QVBoxLayout, QHBoxLayout,
    QListWidget, QListWidgetItem, QPushButton, QLabel, QDialogButtonBox,
)

from config import (
    DATA_FILE, BACKUP_DIR, BACKUP_KEEP_DEFAULT, BACKUP_TIME_DEFAULT,
    MEDIA_BASE_DIR, TRASH_DIR,
)
from services.archive_service import (
    collect_media, empty_trash_dir, export_backup_zip, import_backup_zip,
    inspect_backup_zip, list_backup_files, list_trash_files,
    restore_trash_file, trash_backup_file,
)
from services.ai_credentials import KEY_FIELDS, LEGACY_KEY, protect_settings, strip_credentials
from services.import_service import (
    IMPORT_CONFLICT_APPEND, IMPORT_CONFLICT_REPLACE, merge_imported_groups,
    merge_imported_settings, restore_settings,
)
from services.data_store import (
    DataValidationError,
    atomic_write_json, build_document, load_json_document,
    rotate_backups,
)
from services.media_paths import MEDIA_SUBDIRECTORIES, resolve_media_path
from services.media_references import MEDIA_REFERENCE_RE, media_value
from utils import logger


class ArchiveWorker(QThread):
    error = None

    def __init__(self, action):
        super().__init__()
        self.action = action

    def run(self):
        try:
            self.result = self.action()
        except Exception as exc:
            self.error = exc


def run_archive(parent, title, action):
    if not isinstance(parent, QWidget):
        return action()
    progress = QProgressDialog(title, '', 0, 0, parent)
    progress.setWindowTitle('数据管理')
    progress.setCancelButton(None)
    progress.setMinimumDuration(0)
    worker = ArchiveWorker(action)
    worker.finished.connect(progress.accept)
    parent._archive_busy = True
    try:
        worker.start()
        progress.exec()
    finally:
        worker.wait()
        progress.deleteLater()
        parent._archive_busy = False
    if worker.error:
        raise worker.error
    return worker.result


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
            else:
                if LEGACY_KEY in self.settings:
                    try:
                        protected = protect_settings(self.settings)
                        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
                        snapshot = os.path.join(BACKUP_DIR, f'Date_snapshot_{timestamp}.json')
                        self._write_backup(snapshot, obj)
                        atomic_write_json(path, {**obj, 'settings': protected})
                    except Exception:
                        QMessageBox.warning(
                            self, 'API Key 迁移失败',
                            '旧凭据尚未加密。原文件已保留，后续保存时会重试。',
                        )
                    else:
                        self.settings = protected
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
                '原数据文件加载失败。请先重命名保留原文件，再导入有效数据。'
            )
            return False

        try:
            protected = protect_settings(settings)
            document = build_document(data, group_order, protected)
            atomic_write_json(DATA_FILE, document)
            if getattr(self, '_usage_dirty', False):
                self._usage_timer.stop()
                self._usage_dirty = False
            if LEGACY_KEY in settings:
                for field in KEY_FIELDS:
                    settings.pop(field, None)
                    if field in protected:
                        settings[field] = protected[field]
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
        if not self._flush_pending_stats() or getattr(self, '_data_write_blocked', False) or not os.path.exists(DATA_FILE):
            return
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_path = os.path.join(BACKUP_DIR, f'Date_backup_{timestamp}.json')
        try:
            self._write_backup(backup_path)
            rotate_backups(BACKUP_DIR, self.settings.get('backup_keep', BACKUP_KEEP_DEFAULT))
            logger.info('定时备份完成: %s', backup_path)
        except (OSError, ValueError) as e:
            logger.error('定时备份失败: %s', e)

    def _flush_pending_stats(self):
        return not getattr(self, '_usage_dirty', False) or self._flush_usage()

    def _create_pre_action_snapshot(self):
        if not self._flush_pending_stats():
            return None
        source = self._data_file_path()
        if getattr(self, '_data_write_blocked', False) or not source:
            return None
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        backup_path = os.path.join(BACKUP_DIR, f'Date_snapshot_{timestamp}.json')
        try:
            self._write_backup(backup_path, load_json_document(source))
            return backup_path
        except (OSError, ValueError) as e:
            logger.warning('创建操作前快照失败: %s', e)
            return None

    @staticmethod
    def _write_backup(path, document=None):
        if document is None:
            document = load_json_document(DATA_FILE)
        atomic_write_json(path, {**document, 'settings': strip_credentials(document['settings'])})

    # ---- 导入 / 导出 --------------------------------------------------

    def _export_document(self, include_settings):
        settings = strip_credentials(self.settings) if include_settings else {}
        return build_document(self.data, self.group_order, settings)

    def export_data(self, *, include_settings=False):
        path, _ = QFileDialog.getSaveFileName(
            self, '导出数据', '', 'JSON文件 (*.json)')
        if path:
            try:
                document = self._export_document(include_settings)
                atomic_write_json(path, document)
                scope = '话术和设置' if include_settings else '话术'
                QMessageBox.information(self, '导出成功', f'{scope}已导出到 {path}')
            except Exception as e:
                QMessageBox.warning(self, '导出失败', str(e))

    def _prepare_import(self):
        if getattr(self, '_paste_target_hwnd', None):
            QMessageBox.warning(self, '操作已暂停', '请等待当前粘贴任务完成。')
            return False
        source = self._data_file_path()
        if not source:
            return True
        if getattr(self, '_data_write_blocked', False):
            QMessageBox.warning(self, '请先保留原文件',
                                f'请将无法读取的 {source} 重命名后再恢复，避免覆盖原文件。')
            return False
        if self._create_pre_action_snapshot():
            return True
        QMessageBox.warning(self, '操作已停止', '无法创建操作前快照，请检查磁盘空间和备份目录权限。')
        return False

    def _commit_import(self, data, order, settings):
        blocked = getattr(self, '_data_write_blocked', False)
        self._data_write_blocked = False
        try:
            if not self._save_document(data, order, settings):
                self._data_write_blocked = blocked
                return False
        except Exception:
            self._data_write_blocked = blocked
            raise
        self.data, self.group_order, self.settings = data, order, settings
        return True

    def _refresh_import(self, old_settings):
        if hasattr(self, "search_warmup"):
            self.search_warmup.rebuild()
        self.refresh_group_list()
        self.refresh_entry_list()
        if self.settings != old_settings and hasattr(self, 'apply_settings'):
            self.apply_settings(old_settings, self.settings)

    def import_data(self, *, include_settings=False):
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

                if not self._prepare_import():
                    return
                data, order, _ = merge_imported_groups(
                    self.data, self.group_order, imported_data, imported_order, conflict_strategy,
                )
                old = self.settings
                settings = merge_imported_settings(old, obj['settings']) if include_settings else old
                if not self._commit_import(data, order, settings):
                    return
                self._refresh_import(old)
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
                summary = '数据已导入。' if include_settings else '话术已导入，本机设置已保留。'
                QMessageBox.information(self, '导入成功', summary + detail)
            except Exception as e:
                QMessageBox.warning(self, '导入失败', str(e))

    def export_zip_data(self, *, include_settings=False):
        prefix = 'QuickReply_backup' if include_settings else 'QuickReply_replies'
        default_name = f'{prefix}_{datetime.now().strftime("%Y%m%d_%H%M%S")}.zip'
        path, _ = QFileDialog.getSaveFileName(
            self, '导出 ZIP', default_name, 'ZIP 文件 (*.zip)'
        )
        if not path:
            return
        try:
            document = self._export_document(include_settings)
            _, missing = run_archive(self, '正在核对附件…', lambda: collect_media(document['data'], MEDIA_BASE_DIR))
            if missing and QMessageBox.question(
                self, '附件不完整', f'缺少 {len(missing)} 个附件：\n' + '\n'.join(missing[:20]) +
                '\n是否继续导出不完整的 ZIP？', QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                return
            media_count = run_archive(self, '正在打包附件…', lambda: export_backup_zip(
                path, document, MEDIA_BASE_DIR, allow_missing=bool(missing)))

            scope = '话术和设置' if include_settings else '话术'
            QMessageBox.information(
                self, '导出成功',
                f'{scope}已导出到 {path}\n共打包 {media_count} 个关联附件，缺失 {len(missing)} 个。',
            )
        except Exception as e:
            QMessageBox.warning(self, '导出失败', str(e))

    def import_zip_data(self, *, include_settings=False):
        path, _ = QFileDialog.getOpenFileName(
            self, '导入 ZIP', '', 'ZIP 文件 (*.zip)'
        )
        if not path:
            return
        try:
            doc, _ = run_archive(self, '正在检查备份…', lambda: inspect_backup_zip(path, MEDIA_BASE_DIR))
            conflicts = [name for name in doc.get('data', {}) if name in self.data]
            conflict_strategy = None
            if conflicts:
                conflict_strategy = self._ask_import_conflict_strategy(conflicts)
                if conflict_strategy is None:
                    return

            if not self._prepare_import():
                return
            old = self.settings
            data, order = deepcopy(self.data), list(self.group_order)
            with ExitStack() as rollback:
                merged, groups, incoming, _, copied = run_archive(
                    self, '正在解压并核对附件…', lambda: import_backup_zip(
                        path, data, order, MEDIA_BASE_DIR, conflict_strategy,
                        rollback=rollback, expected=doc,
                    ),
                )
                settings = merge_imported_settings(old, incoming) if include_settings else old
                if not self._commit_import(merged, groups, settings):
                    return
                rollback.pop_all()
            self._refresh_import(old)
            summary = '数据已导入。' if include_settings else '话术已导入，本机设置已保留。'
            QMessageBox.information(self, '导入成功', f'{summary}共还原/复制 {copied} 个媒体文件。')
        except Exception as e:
            QMessageBox.warning(self, '导入失败', str(e))

    def open_backup_restore_dialog(self, parent=None):
        items = list_backup_files(BACKUP_DIR)
        if not items:
            QMessageBox.information(parent or self, '历史备份', '当前 backup 目录中没有可恢复的备份文件。')
            return
        dialog = QDialog(parent or self)
        dialog.setWindowTitle('从历史备份恢复')
        dialog.setMinimumSize(460, 320)
        layout = QVBoxLayout(dialog)
        hint = QLabel('选择一个历史 JSON 备份（恢复前会自动保留当前快照）。')
        layout.addWidget(hint)
        lst = QListWidget(dialog)
        for info in items:
            ts = datetime.fromtimestamp(info['mtime']).strftime('%Y-%m-%d %H:%M:%S')
            li = QListWidgetItem(f"{info['name']}  ({self._format_size(info['size'])}, {ts})")
            li.setData(256, info['path'])
            lst.addItem(li)
        lst.setCurrentRow(0)
        layout.addWidget(lst)

        btns = QDialogButtonBox()
        restore_btn = btns.addButton('恢复所选备份', QDialogButtonBox.ButtonRole.AcceptRole)
        delete_btn = btns.addButton('删除所选备份', QDialogButtonBox.ButtonRole.ActionRole)
        btns.addButton('关闭', QDialogButtonBox.ButtonRole.RejectRole)
        layout.addWidget(btns)
        btns.rejected.connect(dialog.reject)

        def _do_restore():
            cur = lst.currentItem()
            if not cur:
                return
            backup_path = cur.data(256)
            try:
                obj = load_json_document(backup_path)
            except Exception as e:
                QMessageBox.warning(dialog, '备份无效', str(e))
                return
            confirm = QMessageBox.question(
                dialog, '确认恢复',
                '确定用选中的备份替换当前内存和 Date.json 中的话术数据吗？\n（恢复前会先为当前数据生成一份快照）',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return
            if not self._prepare_import():
                return
            restored_settings = restore_settings(self.settings, obj['settings'])
            old = self.settings
            if self._commit_import(obj['data'], obj['group_order'], restored_settings):
                self._refresh_import(old)
                QMessageBox.information(dialog, '恢复成功', '已从所选备份恢复数据。')
                dialog.accept()

        def _do_delete():
            current = lst.currentItem()
            if current is None:
                return
            name = Path(current.data(256)).name
            confirm = QMessageBox.question(
                dialog, '确认删除备份',
                f'确定删除「{name}」吗？\n文件会移入备份目录的「已删除」文件夹，可手动移回。',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return
            try:
                trash_backup_file(BACKUP_DIR, name)
            except (OSError, ValueError) as error:
                QMessageBox.warning(dialog, '删除备份失败', str(error))
                return
            lst.takeItem(lst.row(current))
            if lst.count() == 0:
                hint.setText('当前没有可恢复的历史备份。')
                restore_btn.setEnabled(False)
                delete_btn.setEnabled(False)

        restore_btn.clicked.connect(_do_restore)
        delete_btn.clicked.connect(_do_delete)
        dialog.exec()
        dialog.deleteLater()

    def open_trash_dialog(self, parent=None):
        dialog = QDialog(parent or self)
        dialog.setWindowTitle('媒体回收区管理')
        dialog.setMinimumSize(480, 340)
        layout = QVBoxLayout(dialog)
        info_label = QLabel('以下文件曾因未被话术引用而移入 media_trash/，可按需还原或清空：')
        layout.addWidget(info_label)
        lst = QListWidget(dialog)
        layout.addWidget(lst)

        def _reload():
            lst.clear()
            for entry in list_trash_files(TRASH_DIR):
                li = QListWidgetItem(
                    f"[{entry['batch']}] {entry['rel_path']}  ({self._format_size(entry['size'])})"
                )
                li.setData(256, entry)
                lst.addItem(li)

        _reload()
        btn_row = QHBoxLayout()
        restore_btn = QPushButton('还原选中文件')
        empty_btn = QPushButton('清空全部回收区')
        close_btn = QPushButton('关闭')
        btn_row.addWidget(restore_btn)
        btn_row.addWidget(empty_btn)
        btn_row.addStretch()
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        def _restore_selected():
            cur = lst.currentItem()
            if not cur:
                return
            entry = cur.data(256)
            try:
                new_rel, _ = restore_trash_file(entry['path'], entry['rel_path'], MEDIA_BASE_DIR)
                _reload()
                QMessageBox.information(dialog, '还原成功', f'已还原到 media_files/{new_rel}')
            except Exception as e:
                QMessageBox.warning(dialog, '还原失败', str(e))

        def _empty_all():
            if lst.count() == 0:
                return
            confirm = QMessageBox.question(
                dialog, '确认清空',
                f'确定永久删除回收区内的 {lst.count()} 个文件吗？此操作不可撤销。',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirm == QMessageBox.StandardButton.Yes:
                removed = empty_trash_dir(TRASH_DIR)
                _reload()
                QMessageBox.information(dialog, '已清空', f'已永久删除 {removed} 个文件。')

        restore_btn.clicked.connect(_restore_selected)
        empty_btn.clicked.connect(_empty_all)
        close_btn.clicked.connect(dialog.accept)
        dialog.exec()
        dialog.deleteLater()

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
                        value = media_value(match)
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
