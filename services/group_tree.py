"""用斜杠分隔分组路径，按树结构管理任意深度的分组。"""

GROUP_SEP = '/'


def split_group_path(name):
    """返回直接父分组的完整路径及当前分组名称。"""
    if not isinstance(name, str):
        return None, ''
    parent, separator, leaf = name.rpartition(GROUP_SEP)
    return (parent if separator else None), leaf


def format_group_display(name, count=None):
    """缩进显示分组名称，窄列表中的缩进最多占用八级空间。"""
    parent, leaf = split_group_path(name)
    depth = min(name.count(GROUP_SEP), 8) if parent is not None else 0
    label = f'{"  " * depth}└ {leaf}' if depth else leaf
    return f'{label} ({count})' if count is not None else label


def _in_branch(path, root):
    return path == root or path.startswith(f'{root}{GROUP_SEP}')


def ordered_groups(group_order):
    """按首次出现的兄弟顺序排列各分支，兼容缺少父分组的历史路径。"""
    recorded = set(group_order)
    children = {}
    seen_paths = set()
    for group in group_order:
        pending = []
        path = group
        while path is not None and path not in seen_paths:
            seen_paths.add(path)
            pending.append(path)
            path, _ = split_group_path(path)
        for child in reversed(pending):
            parent, _ = split_group_path(child)
            children.setdefault(parent, []).append(child)

    result = []
    stack = list(reversed(children.get(None, ())))
    while stack:
        path = stack.pop()
        if path in recorded:
            result.append(path)
        stack.extend(reversed(children.get(path, ())))
    return result


def insert_subgroup_order(group_order, parent_name, full_child_name):
    if split_group_path(full_child_name)[0] != (parent_name or None):
        raise ValueError('分组路径与所属分组不匹配')
    return ordered_groups([*group_order, full_child_name])


def _replace_branch(data, order, old_name, new_name):
    if old_name not in data:
        raise ValueError('分组不存在')
    if new_name == old_name:
        return dict(data), list(order), old_name
    paths = {path: new_name + path[len(old_name):] for path in data if _in_branch(path, old_name)}
    if any(_in_branch(path, new_name) and path not in paths for path in data):
        raise ValueError('目标位置已有同名分组或子分组')
    updated_data = {paths.get(path, path): entries for path, entries in data.items()}
    updated_order = [paths.get(path, path) for path in order]
    return updated_data, updated_order, new_name


def rename_group_tree(data, group_order, old_name, new_leaf_name):
    new_leaf_name = (new_leaf_name or '').strip()
    if not new_leaf_name or GROUP_SEP in new_leaf_name:
        raise ValueError('分组名称不能为空且不能包含“/”')
    parent, _ = split_group_path(old_name)
    new_name = f'{parent}{GROUP_SEP}{new_leaf_name}' if parent is not None else new_leaf_name
    return _replace_branch(data, group_order, old_name, new_name)


def reparent_group_tree(data, group_order, old_name, new_parent):
    if old_name not in data:
        raise ValueError('分组不存在')
    parent, leaf = split_group_path(old_name)
    if (parent or '') == new_parent:
        return dict(data), list(group_order), old_name
    if new_parent and (_in_branch(new_parent, old_name) or new_parent not in data):
        raise ValueError('请选择当前分支以外的现有分组')
    new_name = f'{new_parent}{GROUP_SEP}{leaf}' if new_parent else leaf
    updated_data, order, _ = _replace_branch(data, group_order, old_name, new_name)
    branch = [path for path in order if _in_branch(path, new_name)]
    remaining = [path for path in order if not _in_branch(path, new_name)]
    return updated_data, ordered_groups([*remaining, *branch]), new_name


def delete_group_tree(data, group_order, target_name):
    removed = {path for path in data if _in_branch(path, target_name)}
    new_data = {path: entries for path, entries in data.items() if path not in removed}
    return new_data, [path for path in group_order if path not in removed], removed


def group_sibling_positions(group_order, target_name):
    parent, _ = split_group_path(target_name)
    siblings = [path for path in group_order if split_group_path(path)[0] == parent]
    return siblings, siblings.index(target_name) if target_name in siblings else -1


def move_group_block(group_order, target_name, offset):
    order = ordered_groups(group_order)
    siblings, index = group_sibling_positions(order, target_name)
    dest_index = index + offset
    if index < 0 or not offset or not 0 <= dest_index < len(siblings):
        return list(group_order)
    destination = siblings[dest_index]
    branch = [path for path in order if _in_branch(path, target_name)]
    rest = [path for path in order if not _in_branch(path, target_name)]
    insert_at = rest.index(destination)
    if offset > 0:
        while insert_at < len(rest) and _in_branch(rest[insert_at], destination):
            insert_at += 1
    return rest[:insert_at] + branch + rest[insert_at:]
