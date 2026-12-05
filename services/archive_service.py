"""完整 ZIP 备份包（JSON + 媒体附件）、历史备份与回收区服务。"""

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import zipfile
from html import escape, unescape
from pathlib import Path

from services.ai_credentials import strip_credentials
from services.data_store import (
    DataValidationError,
    merge_imported_groups,
    migrate_document,
    validate_document,
)
from services.media_paths import MEDIA_SUBDIRECTORIES, resolve_media_path

MEDIA_REF_ATTR_RE = re.compile(
    r'''(\b(?:src|href)\s*=\s*)(?:"([^"]*)"|'([^']*)')''',
    re.IGNORECASE,
)


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def _bytes_sha256(data):
    return hashlib.sha256(data).hexdigest()


def _collect_referenced_rel_paths(data, media_base_dir):
    rels = {}
    abs_base = os.path.abspath(media_base_dir)
    for entries in (data or {}).values():
        for entry in entries:
            html = entry.get('html_content', '') if isinstance(entry, dict) else ''
            for match in MEDIA_REF_ATTR_RE.finditer(html):
                raw_val = unescape(match.group(2) if match.group(2) is not None else match.group(3))
                resolved = resolve_media_path(abs_base, raw_val, must_exist=True)
                if resolved:
                    rel = os.path.relpath(resolved, abs_base).replace('\\', '/')
                    rels[rel] = resolved
    return rels


def export_backup_zip(zip_path, document, media_base_dir):
    """把已校验文档和引用的媒体附件打包为完整 ZIP（原子写入）。"""
    validate_document(document)
    document = {**document, 'settings': strip_credentials(document['settings'])}
    target = os.path.abspath(zip_path)
    target_dir = os.path.dirname(target)
    os.makedirs(target_dir, exist_ok=True)
    rels = _collect_referenced_rel_paths(document.get('data', {}), media_base_dir)

    fd, temp_path = tempfile.mkstemp(dir=target_dir, prefix='.zip_export_', suffix='.tmp')
    os.close(fd)
    try:
        with zipfile.ZipFile(temp_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
            payload = json.dumps(document, ensure_ascii=False, indent=2) + '\n'
            zf.writestr('Date.json', payload.encode('utf-8'))
            for rel, abs_file in sorted(rels.items()):
                zf.write(abs_file, f'media_files/{rel}')
        os.replace(temp_path, target)
    except Exception:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise
    return len(rels)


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
    if '..' in rel.split('/') or rel.startswith('/'):
        raise DataValidationError(f'备份包包含非法媒体路径: {name}')
    resolved = resolve_media_path(media_base_dir, rel, must_exist=False)
    if not resolved:
        raise DataValidationError(f'备份包媒体路径越界或不在允许子目录: {name}')
    return rel


def inspect_backup_zip(zip_path, media_base_dir):
    """校验 ZIP 备份包结构与媒体路径安全性，返回 (document, media_entries)。"""
    try:
        zf_ctx = zipfile.ZipFile(zip_path, 'r')
    except zipfile.BadZipFile as e:
        raise DataValidationError('不是有效的 ZIP 备份文件') from e

    with zf_ctx as zf:
        names = {info.filename.replace('\\', '/'): info for info in zf.infolist()}
        if 'Date.json' not in names:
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
                      conflict_strategy=None):
    """从 ZIP 备份包安全导入话术与媒体附件。"""
    document, media_entries = inspect_backup_zip(zip_path, media_base_dir)
    imported_data = document.get('data', {})
    imported_order = document.get('group_order', [])
    conflicts = [name for name in imported_data if name in existing_data]
    if conflicts and conflict_strategy is None:
        return None, None, document.get('settings', {}), conflicts, 0

    abs_base = os.path.abspath(media_base_dir)
    for sub in MEDIA_SUBDIRECTORIES:
        os.makedirs(os.path.join(abs_base, sub), exist_ok=True)

    rel_remap = {}
    copied = 0
    with zipfile.ZipFile(zip_path, 'r') as zf:
        for rel, zip_member in media_entries.items():
            raw_bytes = zf.read(zip_member)
            existing_abs = resolve_media_path(abs_base, rel, must_exist=True)
            if existing_abs and _file_sha256(existing_abs) == _bytes_sha256(raw_bytes):
                rel_remap[rel] = rel
                continue
            new_rel, dest_abs = _unique_media_destination(abs_base, rel)
            os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
            with open(dest_abs, 'wb') as out:
                out.write(raw_bytes)
            rel_remap[rel] = new_rel
            copied += 1

    if rel_remap:
        for entries in imported_data.values():
            for entry in entries:
                html = entry.get('html_content', '')
                if not html:
                    continue

                def _rewrite(match):
                    prefix = match.group(1)
                    raw_val = unescape(match.group(2) if match.group(2) is not None else match.group(3))
                    norm = raw_val.replace('\\', '/')
                    if norm in rel_remap:
                        return f'{prefix}"{escape(rel_remap[norm])}"'
                    return match.group(0)

                entry['html_content'] = MEDIA_REF_ATTR_RE.sub(_rewrite, html)

    merged_data, merged_order, conflicts = merge_imported_groups(
        existing_data, existing_order, imported_data, imported_order, conflict_strategy,
    )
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
