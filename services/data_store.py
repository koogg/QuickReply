import json
import os
import tempfile

from services.group_tree import ordered_groups
from services.settings_service import normalize_settings


CURRENT_SCHEMA_VERSION = 1
LEGACY_SCHEMA_VERSION = 0


class DataValidationError(ValueError):
    """数据文件结构或版本不受当前程序支持。"""


def _validate_string_list(value, field_name):
    if not isinstance(value, list):
        raise DataValidationError(f'{field_name} 必须是数组')
    if not all(isinstance(item, str) for item in value):
        raise DataValidationError(f'{field_name} 中的每一项都必须是字符串')


def validate_document(document):
    """校验当前版本的数据文档，不静默修复异常业务数据。"""
    if not isinstance(document, dict):
        raise DataValidationError('数据文件顶层必须是对象')

    version = document.get('schema_version')
    if isinstance(version, bool) or not isinstance(version, int):
        raise DataValidationError('schema_version 必须是整数')
    if version != CURRENT_SCHEMA_VERSION:
        raise DataValidationError(
            f'不支持的数据版本 {version}，当前仅支持 {CURRENT_SCHEMA_VERSION}'
        )

    data = document.get('data')
    if not isinstance(data, dict):
        raise DataValidationError('data 必须是对象')
    for group_name, entries in data.items():
        if not isinstance(group_name, str):
            raise DataValidationError('分组名称必须是字符串')
        if not isinstance(entries, list):
            raise DataValidationError(f'分组“{group_name}”的话术必须是数组')
        for index, entry in enumerate(entries):
            prefix = f'分组“{group_name}”的第 {index + 1} 条话术'
            if not isinstance(entry, dict):
                raise DataValidationError(f'{prefix}必须是对象')
            if not isinstance(entry.get('html_content', ''), str):
                raise DataValidationError(f'{prefix}的 html_content 必须是字符串')
            _validate_string_list(entry.get('tags', []), f'{prefix}的 tags')
            for str_field in ('id', 'title', 'color', 'last_used_at', 'hotkey'):
                if str_field in entry and not isinstance(entry[str_field], str):
                    raise DataValidationError(f'{prefix}的 {str_field} 必须是字符串')
            if 'pinned' in entry and not isinstance(entry['pinned'], bool):
                raise DataValidationError(f'{prefix}的 pinned 必须是布尔值')
            for field in ('use_count', 'shortcut_order'):
                if field in entry and (type(entry[field]) is not int or entry[field] < 0):
                    raise DataValidationError(f'{prefix}的 {field} 必须是非负整数')

    _validate_string_list(document.get('group_order'), 'group_order')
    if not isinstance(document.get('settings'), dict):
        raise DataValidationError('settings 必须是对象')


def migrate_document(document):
    """迁移旧格式，并规范化当前程序使用的备份设置。"""
    if not isinstance(document, dict):
        raise DataValidationError('数据文件顶层必须是对象')

    version = document.get('schema_version', LEGACY_SCHEMA_VERSION)
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise DataValidationError('schema_version 必须是非负整数')
    if version > CURRENT_SCHEMA_VERSION:
        raise DataValidationError(
            f'数据版本 {version} 高于当前程序支持的 {CURRENT_SCHEMA_VERSION}，'
            '请升级 QuickReply 后再打开'
        )

    migrated = dict(document)
    if version == LEGACY_SCHEMA_VERSION:
        migrated.setdefault('data', {})
        migrated.setdefault('group_order', [])
        migrated.setdefault('settings', {})
        migrated['schema_version'] = 1
        version = 1

    if version != CURRENT_SCHEMA_VERSION:
        raise DataValidationError(f'缺少从数据版本 {version} 开始的迁移步骤')
    validate_document(migrated)
    data = migrated['data']
    if any('_pinyin' in entry for entries in data.values() for entry in entries):
        data = migrated['data'] = {
            group: [{k: v for k, v in entry.items() if k != '_pinyin'} for entry in entries]
            for group, entries in data.items()
        }
    migrated['group_order'] = ordered_groups([
        *(name for name in migrated['group_order'] if name in data), *data,
    ])
    migrated['settings'] = normalize_settings(migrated['settings'])
    return migrated


def load_json_document(path):
    with open(path, 'r', encoding='utf-8') as file:
        return migrate_document(json.load(file))


def _copy_entry(entry):
    if not isinstance(entry, dict):
        return entry  # 由 validate_document 统一报告字段错误
    result = entry.copy()
    result.pop('_pinyin', None)
    return result


def prepare_document(data, group_order, settings):
    """构造待校验的写入快照，兼容含旧版拼音缓存的话术。"""
    return {
        'schema_version': CURRENT_SCHEMA_VERSION,
        'data': {group: [_copy_entry(entry) for entry in entries] for group, entries in data.items()},
        'group_order': (
            list(group_order) if isinstance(group_order, list) else group_order
        ),
        'settings': dict(settings) if isinstance(settings, dict) else settings,
    }


def build_document(data, group_order, settings):
    document = prepare_document(data, group_order, settings)
    validate_document(document)
    return document


def _large_document(data):
    # 按正文字符和记录数估算，避免长富文本和海量短话术产生大块临时字符串。
    budget = 8 * 1024 * 1024
    for entries in data.values():
        for entry in entries:
            budget -= 256 + len(entry.get('html_content', '')) + len(entry.get('title', ''))
            if budget <= 0:
                return True
    return False


def atomic_write_json(path, document):
    """在目标同目录写临时文件，落盘完成后原子替换目标文件。"""
    validate_document(document)
    absolute_path = os.path.abspath(path)
    directory = os.path.dirname(absolute_path)
    os.makedirs(directory, exist_ok=True)
    prefix = f'.{os.path.basename(absolute_path)}.'
    fd, temp_path = tempfile.mkstemp(
        dir=directory, prefix=prefix, suffix='.tmp', text=True
    )
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as file:
            if _large_document(document['data']):
                json.dump(document, file, ensure_ascii=False, indent=2)
            else:
                file.write(json.dumps(document, ensure_ascii=False, indent=2))
            file.write('\n')
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, absolute_path)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise


def rotate_backups(backup_dir, keep):
    """保留最新的指定份数，返回成功删除的旧备份路径。"""
    keep = max(1, int(keep))
    if not os.path.isdir(backup_dir):
        return []
    backups = sorted(
        (
            os.path.join(backup_dir, name)
            for name in os.listdir(backup_dir)
            if name.startswith('Date_backup_') and name.endswith('.json')
        ),
        key=os.path.getmtime,
    )
    removed = []
    while len(backups) > keep:
        path = backups.pop(0)
        try:
            os.remove(path)
            removed.append(path)
        except OSError:
            continue
    return removed
