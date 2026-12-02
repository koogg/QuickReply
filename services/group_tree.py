"""两级分组（父分组 / 子分组）路径与树形排序操作。"""

GROUP_SEP = '/'


def is_subgroup(name):
    return isinstance(name, str) and GROUP_SEP in name


def split_group_path(name):
    """拆分分组路径；顶层分组返回 (None, name)，二级分组返回 (parent, child)。"""
    if not isinstance(name, str):
        return None, ''
    if GROUP_SEP in name:
        parent, child = name.split(GROUP_SEP, 1)
        return parent, child
    return None, name


def format_group_display(name, count=None):
    """构造列表/下拉框展示文本，二级分组自动缩进。"""
    parent, leaf = split_group_path(name)
    label = f'  └ {leaf}' if parent is not None else leaf
    if count is not None:
        return f'{label} ({count})'
    return label


def insert_subgroup_order(group_order, parent_name, full_child_name):
    """把新建二级分组插入到所属父分组及已有子分组末尾。"""
    order = list(group_order)
    if full_child_name in order:
        return order
    if parent_name not in order:
        order.append(full_child_name)
        return order
    insert_at = order.index(parent_name) + 1
    prefix = f'{parent_name}{GROUP_SEP}'
    while insert_at < len(order) and order[insert_at].startswith(prefix):
        insert_at += 1
    order.insert(insert_at, full_child_name)
    return order


def rename_group_tree(data, group_order, old_name, new_leaf_name):
    """重命名顶层分组（同步迁移子分组）或重命名二级分组。"""
    new_leaf_name = (new_leaf_name or '').strip()
    if not new_leaf_name or GROUP_SEP in new_leaf_name:
        raise ValueError('分组名称不能为空且不能包含“/”')
    parent, _ = split_group_path(old_name)
    new_name = f'{parent}{GROUP_SEP}{new_leaf_name}' if parent is not None else new_leaf_name
    if new_name != old_name and new_name in data:
        raise ValueError('分组已存在')

    new_data = dict(data)
    new_order = list(group_order)
    if parent is not None:
        new_data[new_name] = new_data.pop(old_name)
        new_order = [new_name if g == old_name else g for g in new_order]
        return new_data, new_order, new_name

    old_prefix = f'{old_name}{GROUP_SEP}'
    new_prefix = f'{new_name}{GROUP_SEP}'
    new_data[new_name] = new_data.pop(old_name)
    for key in list(new_data):
        if key.startswith(old_prefix):
            sub_leaf = key[len(old_prefix):]
            new_sub = f'{new_prefix}{sub_leaf}'
            new_data[new_sub] = new_data.pop(key)
    updated_order = []
    for g in new_order:
        if g == old_name:
            updated_order.append(new_name)
        elif g.startswith(old_prefix):
            updated_order.append(f'{new_prefix}{g[len(old_prefix):]}')
        else:
            updated_order.append(g)
    return new_data, updated_order, new_name


def delete_group_tree(data, group_order, target_name):
    """删除分组；若为顶层分组则一并删除其下所有二级分组。"""
    new_data = dict(data)
    parent, _ = split_group_path(target_name)
    removed = {target_name}
    if parent is None:
        prefix = f'{target_name}{GROUP_SEP}'
        for key in list(new_data):
            if key.startswith(prefix):
                removed.add(key)
    for key in removed:
        new_data.pop(key, None)
    new_order = [g for g in group_order if g not in removed]
    return new_data, new_order, removed


def move_group_block(group_order, target_name, offset):
    """移动分组顺序：子分组在同父级内移动；顶层分组连同其子分组整体移动。"""
    if target_name not in group_order or offset == 0:
        return list(group_order)
    order = list(group_order)
    parent, _ = split_group_path(target_name)
    if parent is not None:
        prefix = f'{parent}{GROUP_SEP}'
        sibling_indices = [i for i, g in enumerate(order) if g.startswith(prefix)]
        pos = sibling_indices.index(order.index(target_name))
        target_pos = pos + offset
        if 0 <= target_pos < len(sibling_indices):
            i1, i2 = sibling_indices[pos], sibling_indices[target_pos]
            order[i1], order[i2] = order[i2], order[i1]
        return order

    # 顶层分组按块切分（父分组紧跟其子分组）
    blocks = []
    for g in order:
        p, _ = split_group_path(g)
        if p is None or not blocks:
            blocks.append([g])
        else:
            blocks[-1].append(g)
    block_idx = next((idx for idx, blk in enumerate(blocks) if blk[0] == target_name), None)
    if block_idx is None:
        return order
    target_idx = block_idx + offset
    if 0 <= target_idx < len(blocks):
        blocks[block_idx], blocks[target_idx] = blocks[target_idx], blocks[block_idx]
    return [g for blk in blocks for g in blk]
