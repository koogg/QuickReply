"""话术快捷栏顺序与批量整理。"""

from copy import deepcopy
from uuid import uuid4


def ordered_shortcuts(data, groups):
    shortcuts = [
        (group, index, entry)
        for group in groups
        for index, entry in enumerate(data.get(group, ()))
        if 'shortcut_order' in entry
    ]
    return sorted(shortcuts, key=lambda row: row[2]['shortcut_order'])


def set_shortcut_order(data, shortcuts, order):
    ranking = {position: rank for rank, position in enumerate(order)}
    previous = {(group, index) for group, index, _ in shortcuts}
    updated = dict(data)
    for group, index in previous | ranking.keys():
        if updated[group] is data[group]:
            updated[group] = data[group].copy()
        entry = dict(data[group][index])
        rank = ranking.get((group, index))
        if rank is None:
            entry.pop('shortcut_order', None)
        else:
            entry['shortcut_order'] = rank
        updated[group][index] = entry
    return updated


def edit_selected_metadata(data, positions, color, tags):
    updated = dict(data)
    for group, indices in positions.items():
        for index in indices:
            original = data[group][index]
            entry = dict(original)
            if color is not None and color != original.get('color', ''):
                entry['color'] = color
            existing = original.get('tags', [])
            added = list(dict.fromkeys(tag for tag in tags if tag not in existing))
            if added:
                entry['tags'] = [*existing, *added]
                entry.pop('_pinyin', None)
            if entry != original:
                if updated[group] is data[group]:
                    updated[group] = data[group].copy()
                updated[group][index] = entry
    return updated


def move_selected_rows(entries, indices, offset):
    """同组所选话术各移动一位，保持选中和未选中话术各自的相对顺序。"""
    position = sorted(set(indices))
    if (not position or offset not in (-1, 1)
            or position[0] < 0 or position[-1] >= len(entries)
            or position[0] + offset < 0 or position[-1] + offset >= len(entries)):
        return None
    reordered = list(entries)
    order = position if offset < 0 else reversed(position)
    for index in order:
        target = index + offset
        reordered[index], reordered[target] = reordered[target], reordered[index]
    return reordered, [index + offset for index in position]


def transfer_entries(data, group_order, positions, target, *, copy_entries):
    """按分组和组内原顺序追加到目标，返回待保存的数据和新增位置。"""
    if target not in data:
        raise ValueError('目标分组不存在')
    for group, indices in positions.items():
        if group not in data or group not in group_order or any(
            type(index) is not int or not 0 <= index < len(data[group]) for index in indices
        ):
            raise ValueError('所选话术已变化，请重新选择')

    updated = dict(data)
    appended = []
    for group in group_order:
        indices = positions.get(group)
        if not indices or (group == target and not copy_entries):
            continue
        entries = data[group]
        selected = [entries[index] for index in sorted(indices)]
        if copy_entries:
            for original in selected:
                entry = deepcopy(original)
                for key in ('_pinyin', 'use_count', 'last_used_at', 'shortcut_order', 'hotkey'):
                    entry.pop(key, None)
                entry['id'] = uuid4().hex
                appended.append(entry)
        else:
            appended.extend(selected)
            updated[group] = [entry for index, entry in enumerate(entries) if index not in indices]

    if not appended:
        return None
    start = len(data[target])
    updated[target] = [*data[target], *appended]
    return updated, set(range(start, start + len(appended)))
