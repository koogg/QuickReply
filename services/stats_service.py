"""纯本地使用次数与每日发送统计服务。"""

from datetime import date, datetime, timedelta

from services.search_service import get_entry_preview


def record_entry_usage(entry):
    """递增话术使用次数并记录最近使用时间。"""
    if not isinstance(entry, dict):
        return
    current = entry.get('use_count', 0)
    if isinstance(current, bool) or not isinstance(current, int) or current < 0:
        current = 0
    entry['use_count'] = current + 1
    entry['last_used_at'] = datetime.now().isoformat(timespec='seconds')


def record_daily_send(settings, *, today=None, keep_days=60):
    """在 settings['usage_daily'] 中累加当天发送次数并裁剪过期天数。"""
    if not isinstance(settings, dict):
        return
    if today is None:
        today = date.today()
    daily = settings.get('usage_daily')
    if not isinstance(daily, dict):
        daily = {}
    key = today.isoformat()
    prev = daily.get(key, 0)
    if isinstance(prev, bool) or not isinstance(prev, int) or prev < 0:
        prev = 0
    daily[key] = prev + 1

    cutoff = (today - timedelta(days=max(1, int(keep_days)))).isoformat()
    settings['usage_daily'] = {
        k: v for k, v in sorted(daily.items())
        if isinstance(k, str) and k >= cutoff and isinstance(v, int) and not isinstance(v, bool)
    }


def summarize_usage(data, group_order, settings, *, today=None):
    """汇总本机话术总量、累计/今日/近30日发送数、常用排行与分组分布。"""
    if today is None:
        today = date.today()
    today_key = today.isoformat()
    cutoff_30 = (today - timedelta(days=29)).isoformat()

    daily = (settings or {}).get('usage_daily', {})
    if not isinstance(daily, dict):
        daily = {}
    today_sends = daily.get(today_key, 0) if isinstance(daily.get(today_key, 0), int) else 0
    last_30_sends = sum(
        v for k, v in daily.items()
        if isinstance(k, str) and cutoff_30 <= k <= today_key
        and isinstance(v, int) and not isinstance(v, bool)
    )

    total_entries = 0
    total_sends = 0
    entry_rows = []
    group_totals = []
    for group in group_order or []:
        entries = (data or {}).get(group, [])
        total_entries += len(entries)
        g_sends = 0
        for entry in entries:
            count = entry.get('use_count', 0)
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                count = 0
            g_sends += count
            total_sends += count
            if count > 0:
                entry_rows.append({
                    'group': group,
                    'preview': get_entry_preview(entry, 36),
                    'use_count': count,
                    'last_used_at': entry.get('last_used_at', ''),
                })
        group_totals.append((group, len(entries), g_sends))

    entry_rows.sort(key=lambda r: (r['use_count'], r['last_used_at']), reverse=True)
    return {
        'total_entries': total_entries,
        'total_sends': total_sends,
        'today_sends': today_sends,
        'last_30_days_sends': last_30_sends,
        'top_entries': entry_rows[:10],
        'group_totals': group_totals,
    }


def clear_usage_stats(data, settings):
    """清空所有话术的本地使用次数及每日发送记录。"""
    for entries in (data or {}).values():
        for entry in entries:
            if isinstance(entry, dict):
                entry.pop('use_count', None)
                entry.pop('last_used_at', None)
    if isinstance(settings, dict):
        settings.pop('usage_daily', None)
