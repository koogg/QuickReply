"""导入分组与配置合并策略，保持输入文档不变。"""
from copy import deepcopy

from services.ai_credentials import KEY_FIELDS, strip_credentials
from services.group_tree import ordered_groups
from services.ai_prompts import load_prompts, prompt_settings

IMPORT_CONFLICT_REPLACE = 'replace'
IMPORT_CONFLICT_APPEND = 'append'

LOCAL_SETTINGS = frozenset({
    'trigger_type', 'trigger_key', 'double_key',
    'dock_enabled', 'dock_position', 'dock_width', 'dock_height', 'dock_hotkey', 'dock_group_filter',
    'floating_search_enabled', 'startup_enabled',
    'backup_enabled', 'backup_time', 'backup_keep', 'window_geometry',
})


def merge_imported_settings(current, incoming):
    preserved = LOCAL_SETTINGS
    if any(current.get(key) for key in KEY_FIELDS):
        preserved = preserved | {'ai_base_url'}
    if 'ai_system_prompt' in incoming and 'ai_prompt_template' not in incoming:
        # 旧备份只带一条正文。切换到该模板，同时保留本机其他模板的微调。
        selected, imported = load_prompts(incoming)
        _, texts = load_prompts(current)
        texts[selected] = imported[selected]
        incoming = {**incoming, **prompt_settings(selected, texts)}
    return {
        **current,
        **{key: value for key, value in strip_credentials(incoming or {}).items()
           if key not in preserved},
    }


def restore_settings(current, incoming):
    settings = strip_credentials(incoming)
    if any(current.get(key) for key in KEY_FIELDS):
        settings['ai_base_url'] = current.get('ai_base_url', '')
    settings.update({key: current[key] for key in KEY_FIELDS if key in current})
    return settings


def merge_imported_groups(existing_data, existing_order, imported_data,
                          imported_order, conflict_strategy=None, *, detached=False):
    """合并导入分组，返回新的 data、group_order 和同名分组列表。"""
    conflicts = [name for name in imported_data if name in existing_data]
    if conflicts and conflict_strategy not in {
        IMPORT_CONFLICT_REPLACE, IMPORT_CONFLICT_APPEND,
    }:
        raise ValueError('存在同名分组时必须指定替换或追加策略')

    # ZIP 工作线程已持有独立快照。追加时仍创建新列表，避免改变快照。
    merged_data = dict(existing_data) if detached else deepcopy(existing_data)
    merged_order = list(existing_order)
    ordered_imports = []
    seen = set()
    for name in list(imported_order) + list(imported_data):
        if name in imported_data and name not in seen:
            ordered_imports.append(name)
            seen.add(name)

    for name in ordered_imports:
        entries = deepcopy(imported_data[name])
        if name in merged_data:
            if conflict_strategy == IMPORT_CONFLICT_REPLACE:
                merged_data[name] = entries
            else:
                merged_data[name] = list(merged_data[name]) + entries
        else:
            merged_data[name] = entries
            if name not in merged_order:
                merged_order.append(name)

    return merged_data, ordered_groups(merged_order), conflicts
