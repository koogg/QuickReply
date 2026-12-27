"""完整 ZIP 备份包（JSON + 媒体附件）、历史备份与回收区服务。"""

import hashlib
import json
import os
from contextlib import ExitStack
from dataclasses import dataclass
import shutil
import stat
import tempfile
import zipfile
from html import escape
from pathlib import Path

from services.ai_credentials import strip_credentials
from services.data_store import (
    DataValidationError,
    migrate_document,
    validate_document,
)
from services.import_service import merge_imported_groups
from services.media_paths import MEDIA_SUBDIRECTORIES, FileVersion, file_version, media_identity, resolve_media_path
from services.media_references import MEDIA_REFERENCE_RE, media_value, is_media_reference

MAX_MEMBERS = 10000
MAX_JSON = 128 * 1024**2
MAX_FILE = 2 * 1024**3
MAX_TOTAL = 8 * 1024**3


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def collect_media(data, media_base_dir):
    rels, missing, seen = {}, set(), set()
    abs_base = os.path.realpath(media_base_dir)
    for entries in (data or {}).values():
        for entry in entries:
            html = entry.get('html_content', '') if isinstance(entry, dict) else ''
            for match in MEDIA_REFERENCE_RE.finditer(html):
                raw_val = media_value(match)
                if raw_val in seen:
                    continue
                seen.add(raw_val)
                resolved = resolve_media_path(abs_base, raw_val, must_exist=True)
                if resolved:
                    rel = os.path.relpath(resolved, abs_base).replace('\\', '/')
                    rels[rel] = resolved
                elif is_media_reference(raw_val):
                    missing.add(raw_val)
    return rels, sorted(missing)


@dataclass(frozen=True)
class BackupPlan:
    base: str
    payload: bytes
    files: tuple[tuple[str, FileVersion], ...]
    missing: tuple[str, ...]


def prepare_backup_zip(document, media_base_dir):
    """固定凭据清理后的正文与附件清单，用户确认后不再扫描 HTML。"""
    validate_document(document)
    document = {**document, 'settings': strip_credentials(document['settings'])}
    base = os.path.realpath(media_base_dir)
    rels, missing = collect_media(document['data'], base)
    if len(rels) + 1 > MAX_MEMBERS:
        raise DataValidationError('备份包文件数量过多')
    payload = (json.dumps(document, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    total = len(payload)
    if total > min(MAX_JSON, MAX_TOTAL):
        raise DataValidationError('数据超出 ZIP 导入限制，已停止导出')
    files = []
    for rel, path in sorted(rels.items()):
        version = media_identity(base, path)
        size = version.size
        total += size
        if size > MAX_FILE or total > MAX_TOTAL:
            raise DataValidationError('数据超出 ZIP 导入限制，已停止导出')
        files.append((rel, version))
    return BackupPlan(base, payload, tuple(files), tuple(missing))


def _write_media(zf, base, rel, expected):
    path = os.path.join(base, rel)
    message = f'附件已变化，请重新导出：{rel}'
    if media_identity(base, path) != expected:
        raise DataValidationError(message)
    with open(path, 'rb') as source:
        if file_version(os.fstat(source.fileno())) != expected:
            raise DataValidationError(message)
        info = zipfile.ZipInfo.from_file(path, f'media_files/{rel}')
        info.compress_type = zipfile.ZIP_DEFLATED
        with zf.open(info, 'w') as output:
            remaining = expected.size
            while remaining:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise DataValidationError(message)
                output.write(chunk)
                remaining -= len(chunk)
        if file_version(os.fstat(source.fileno())) != expected:
            raise DataValidationError(message)


def write_backup_zip(zip_path, plan, *, allow_missing=False):
    """只写入预检过的附件。源文件变化时丢弃临时包，保留原目标。"""
    if plan.missing and not allow_missing:
        raise DataValidationError(f'缺少 {len(plan.missing)} 个附件，已取消导出')
    target = os.path.abspath(zip_path)
    target_dir = os.path.dirname(target)
    os.makedirs(target_dir, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(dir=target_dir, prefix='.zip_export_', suffix='.tmp')
    os.close(fd)
    try:
        with zipfile.ZipFile(temp_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('Date.json', plan.payload)
            for rel, expected in plan.files:
                _write_media(zf, plan.base, rel, expected)
        os.replace(temp_path, target)
    except Exception:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise
    return len(plan.files)


def export_backup_zip(zip_path, document, media_base_dir, *, allow_missing=False):
    plan = prepare_backup_zip(document, media_base_dir)
    return write_backup_zip(zip_path, plan, allow_missing=allow_missing)


def _validate_zip_media_member(info, media_base_dir):
    name = info.filename
    if info.is_dir():
        return None
    mode = (info.external_attr >> 16) & 0o170000
    if mode == stat.S_IFLNK:
        raise DataValidationError(f'备份包包含不允许的符号链接: {name}')
    norm = name.replace('\\', '/')
    if norm == 'Date.json':
        return None
    if not norm.startswith('media_files/'):
        return None
    rel = norm[len('media_files/'):]
    if any(part in ('', '.', '..') or ':' in part or part.endswith((' ', '.'))
           or (os.name == 'nt' and os.path.isreserved(part)) for part in rel.split('/')):
        raise DataValidationError(f'备份包包含非法媒体路径: {name}')
    resolved = resolve_media_path(media_base_dir, rel, must_exist=False)
    if not resolved or Path(resolved) != Path(media_base_dir).resolve() / rel:
        raise DataValidationError(f'备份包媒体路径越界或不在允许子目录: {name}')
    return rel


def inspect_backup_zip(zip_path, media_base_dir):
    """校验 ZIP 备份包结构与媒体路径安全性，返回 (document, media_entries)。"""
    try:
        zf_ctx = zipfile.ZipFile(zip_path, 'r')
    except zipfile.BadZipFile as e:
        raise DataValidationError('不是有效的 ZIP 备份文件') from e

    with zf_ctx as zf:
        if len(zf.infolist()) > MAX_MEMBERS:
            raise DataValidationError('备份包文件数量过多')
        total, names = 0, set()
        for info in zf.infolist():
            key = info.filename.replace('\\', '/').casefold()
            if key in names:
                raise DataValidationError(f'备份包存在重复路径：{info.filename}')
            names.add(key)
            total += info.file_size
            limit = MAX_JSON if key == 'date.json' else MAX_FILE
            if info.file_size > limit or total > MAX_TOTAL:
                raise DataValidationError('备份包解压大小超出限制')
        if 'Date.json' not in zf.namelist():
            raise DataValidationError('ZIP 备份包中缺少 Date.json')
        try:
            raw_doc = json.loads(zf.read('Date.json').decode('utf-8'))
        except Exception as e:
            raise DataValidationError(f'无法解析备份包中的 Date.json: {e}') from e
        document = migrate_document(raw_doc)

        media_entries = {}
        for info in zf.infolist():
            rel = _validate_zip_media_member(info, media_base_dir)
            if rel is not None:
                media_entries[rel] = info.filename
        return document, media_entries


def _unique_media_destination(abs_base, rel):
    dest = resolve_media_path(abs_base, rel, must_exist=False)
    if dest is None:
        raise DataValidationError(f'非法媒体目标路径: {rel}')
    if not os.path.exists(dest):
        return rel, dest
    folder = os.path.dirname(rel)
    stem, ext = os.path.splitext(os.path.basename(rel))
    counter = 1
    while True:
        candidate_rel = f'{folder}/{stem}_{counter}{ext}' if folder else f'{stem}_{counter}{ext}'
        candidate_abs = resolve_media_path(abs_base, candidate_rel, must_exist=False)
        if candidate_abs and not os.path.exists(candidate_abs):
            return candidate_rel, candidate_abs
        counter += 1


def import_backup_zip(zip_path, existing_data, existing_order, media_base_dir,
                      conflict_strategy=None, *, rollback=None, expected=None, detached=False):
    """从 ZIP 备份包安全导入话术与媒体附件。"""
    with open(zip_path, 'rb') as source:
        return _import_archive(source, existing_data, existing_order, media_base_dir,
                               conflict_strategy, rollback, expected, detached)


def _import_archive(zip_path, existing_data, existing_order, media_base_dir,
                    conflict_strategy, rollback, expected, detached):
    document, media_entries = inspect_backup_zip(zip_path, media_base_dir)
    if expected is not None and document != expected:
        raise DataValidationError('备份内容已变化，请重新选择文件')
    imported_data = document.get('data', {})
    imported_order = document.get('group_order', [])
    conflicts = [name for name in imported_data if name in existing_data]
    if conflicts and conflict_strategy is None:
        return None, None, document.get('settings', {}), conflicts, 0

    abs_base = os.path.abspath(media_base_dir)
    if Path(abs_base).resolve() != Path(abs_base).parent.resolve() / Path(abs_base).name:
        raise DataValidationError('媒体目录指向其他位置')
    os.makedirs(abs_base, exist_ok=True)
    rel_remap = {}
    with ExitStack() as undo:
        with tempfile.TemporaryDirectory(dir=abs_base) as stage, zipfile.ZipFile(zip_path) as zf:
            required = sum(zf.getinfo(name).file_size for name in media_entries.values())
            if required > shutil.disk_usage(stage).free:
                raise DataValidationError('磁盘剩余空间不足')
            staged = []
            for rel, member in media_entries.items():
                temp = Path(stage) / str(len(staged))
                with zf.open(member) as src, temp.open('xb') as out:
                    shutil.copyfileobj(src, out, 1024 * 1024)
                existing = resolve_media_path(abs_base, rel, must_exist=True)
                if existing and _file_sha256(existing) == _file_sha256(temp):
                    temp.unlink()
                    rel_remap[rel.casefold()] = rel
                else:
                    staged.append((rel, temp))
            for rel, temp in staged:
                new_rel, dest = _unique_media_destination(abs_base, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                # 同卷硬链接或 Windows 重命名均禁止覆盖已有文件。
                if os.name == 'nt':
                    os.rename(temp, dest)
                else:
                    os.link(temp, dest)
                undo.callback(Path(dest).unlink, missing_ok=True)
                rel_remap[rel.casefold()] = new_rel
            copied = len(staged)

        if rel_remap:
            for entries in imported_data.values():
                for entry in entries:
                    html = entry.get('html_content', '')
                    if not html:
                        continue

                    def _rewrite(match):
                        new_path = rel_remap.get(media_value(match).casefold())
                        if new_path is None:
                            return match.group(0)
                        return match.group(0).split('=', 1)[0] + '="' + escape(new_path) + '"'

                    entry['html_content'] = MEDIA_REFERENCE_RE.sub(_rewrite, html)

        merged_data, merged_order, conflicts = merge_imported_groups(
            existing_data, existing_order, imported_data, imported_order, conflict_strategy,
            detached=detached,
        )
        if rollback is not None:
            rollback.callback(undo.pop_all().close)
        else:
            undo.pop_all()
        return merged_data, merged_order, document.get('settings', {}), conflicts, copied


def list_backup_files(backup_dir):
    """列出 backup 目录中的 JSON 备份文件，按修改时间倒序返回。"""
    if not os.path.isdir(backup_dir):
        return []
    items = []
    for name in os.listdir(backup_dir):
        if name.lower().endswith('.json'):
            full = os.path.join(backup_dir, name)
            if os.path.isfile(full):
                st = os.stat(full)
                items.append({'name': name, 'path': full, 'size': st.st_size, 'mtime': st.st_mtime})
    items.sort(key=lambda x: x['mtime'], reverse=True)
    return items


def trash_backup_file(backup_dir, name):
    """将备份根目录中的单个 JSON 移入已删除目录，保留同名旧文件。"""
    if Path(name).name != name or Path(name).suffix.lower() != '.json':
        raise DataValidationError('请选择备份目录中的 JSON 文件')
    backup_path = Path(backup_dir).absolute()
    root = backup_path.resolve(strict=True)
    if root != backup_path.parent.resolve(strict=True) / backup_path.name:
        raise DataValidationError('备份目录指向其他位置')
    source = root / name
    if source.resolve(strict=True) != source or not source.is_file():
        raise DataValidationError('请选择备份目录中的普通 JSON 文件')
    trash = root / '已删除'
    trash.mkdir(exist_ok=True)
    if trash.resolve(strict=True) != trash:
        raise DataValidationError('已删除备份目录指向其他位置')
    if os.path.lexists(trash / name):
        trash = Path(tempfile.mkdtemp(prefix='备份_', dir=trash))
    return source.rename(trash / name)


def list_trash_files(trash_dir):
    """列出 media_trash 目录中可还原的文件条目。"""
    if not os.path.isdir(trash_dir):
        return []
    trash_root = Path(trash_dir).resolve()
    items = []
    for batch in sorted(trash_root.iterdir(), reverse=True):
        if not batch.is_dir():
            continue
        for sub in sorted(MEDIA_SUBDIRECTORIES):
            sub_dir = batch / sub
            if not sub_dir.is_dir():
                continue
            for file in sorted(sub_dir.iterdir()):
                if file.is_file():
                    rel_media = f'{sub}/{file.name}'
                    items.append({
                        'batch': batch.name,
                        'rel_path': rel_media,
                        'path': str(file),
                        'size': file.stat().st_size,
                    })
    return items


def restore_trash_file(trash_file_path, rel_media_path, media_base_dir):
    """将回收区文件安全还原回 media_files 对应子目录。"""
    abs_base = os.path.abspath(media_base_dir)
    new_rel, dest_abs = _unique_media_destination(abs_base, rel_media_path)
    os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
    shutil.move(trash_file_path, dest_abs)
    return new_rel, dest_abs


def empty_trash_dir(trash_dir):
    """清空 media_trash 下的所有批次回收集录，返回删除文件数。"""
    if not os.path.isdir(trash_dir):
        return 0
    trash_root = Path(trash_dir).resolve()
    removed = 0
    for child in list(trash_root.iterdir()):
        if child.is_dir():
            for p in child.rglob('*'):
                if p.is_file():
                    removed += 1
            shutil.rmtree(child, ignore_errors=True)
    return removed
