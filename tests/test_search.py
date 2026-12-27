from services import search_service


def test_shared_search_preserves_group_indexes_and_favorite_order():
    data = {
        '售前': [{'html_content': '退款'}, {'html_content': '退款', 'use_count': 5}],
        '售后': [
            {'html_content': '退款', 'pinned': True},
            {'html_content': '退款', 'use_count': 5, 'last_used_at': '2026-12-02'},
            {'html_content': '发货', 'pinned': True},
        ],
    }
    groups = ['售前', '缺失', '售后']
    matches = search_service.iter_matching_entries(data, groups, '退款')
    assert [(group, index) for group, index, _, _ in matches] == [
        ('售前', 0), ('售前', 1), ('售后', 0), ('售后', 1),
    ]
    favorites = search_service.iter_matching_entries(data, groups, '退款', favorites_only=True)
    assert [(group, index) for group, index, _, _ in favorites] == [
        ('售后', 0), ('售后', 1), ('售前', 1),
    ]


def test_extract_preview_converts_html_and_truncates():
    assert search_service.extract_preview('<p>你好<br>世界</p>', 4) == '你好 世...'


def test_entry_matches_content_and_tags_case_insensitively():
    entry = {
        'html_content': '<p>Hello Customer</p>',
        'tags': ['售后', 'VIP'],
    }

    assert search_service.entry_matches(entry, 'customer')
    assert search_service.entry_matches(entry, 'vip')
    assert not search_service.entry_matches(entry, 'missing')


def test_entry_matches_pinyin_and_invalidates_cache(monkeypatch):
    entry = {
        'html_content': '<p>你好客户</p>',
        'tags': ['售后'],
    }
    variants = {
        '你好客户': ('nhkh', 'nihaokehu'),
        '售后': ('sh', 'shouhou'),
    }
    monkeypatch.setattr(search_service, 'PINYIN_AVAILABLE', True)
    monkeypatch.setattr(
        search_service, 'get_pinyin_variants',
        lambda text: variants.get(text, ('', '')),
    )

    assert search_service.entry_matches(entry, 'nhkh')
    assert search_service.entry_matches(entry, 'shouhou')
    assert '_pinyin' not in entry
    entry['tags'].clear()
    entry['html_content'] = '已修改'
    assert not search_service.entry_matches(entry, 'nhkh')
    assert not search_service.entry_matches(entry, 'shouhou')
    assert '_pinyin' not in entry


def test_empty_search_matches_every_entry():
    assert search_service.entry_matches({'html_content': '', 'tags': []}, '')


def test_preview_cache_uses_html_content_and_skips_large_inputs():
    cache = search_service._cached_plain_text
    cache.cache_clear()
    assert search_service.extract_preview('<p>原文</p>') == '原文'
    assert search_service.extract_preview('<p>原文</p>', 1) == '原...'
    assert search_service.extract_preview('<p>改后</p>') == '改后'
    assert cache.cache_info().hits == 1
    search_service.extract_preview('字' * 8193)
    assert cache.cache_info().currsize == 2


def test_multi_keyword_search_matches_across_title_body_tags_and_pinyin(monkeypatch):
    entry = {
        'title': '极速发货说明',
        'html_content': '<p>顺丰快递次日达</p>',
        'tags': ['物流', 'VIP'],
    }
    variants = {
        '顺丰快递次日达': ('sfkdcrd', 'shunfengkuadicirida'),
        '极速发货说明': ('jsfhsm', 'jisufahuoshuoming'),
        '物流': ('wl', 'wuliu'),
        'VIP': ('vip', 'vip'),
    }
    monkeypatch.setattr(search_service, 'PINYIN_AVAILABLE', True)
    monkeypatch.setattr(search_service, 'get_pinyin_variants', lambda text: variants.get(text, ('', '')))

    assert search_service.split_search_terms('  sfkd   VIP  sfkd ') == ['sfkd', 'vip']
    assert search_service.entry_matches(entry, 'sfkd 发货')
    assert search_service.entry_matches(entry, 'jsfhsm vip 次日达')
    assert not search_service.entry_matches(entry, 'sfkd 退款')


def test_highlight_span_merging():
    from widgets.entry_delegate import _find_highlight_spans

    assert _find_highlight_spans('顺丰快递次日达', ['快递', '快递次']) == [(2, 5)]
    assert _find_highlight_spans('VIP售后VIP', ['vip']) == [(0, 3), (5, 8)]


def test_search_excerpt_uses_body_only_for_missing_literal_terms():
    from services.search_service import search_match_excerpt
    assert search_match_excerpt('订单已退款', '订单', ['订单', '退款']) == '订单已退款'
    assert search_match_excerpt('PAYMENT', '', ['pay']) == 'PAYMENT'
    for terms in ([], [''], ['tui'], ['订单']):
        assert search_match_excerpt('订单', '订单', terms) == ''
    assert search_match_excerpt('', '', ['缺失']) == ''


def test_mixed_order_numbers_and_non_chinese_keep_full_initials():
    import pytest
    pinyin = pytest.importorskip('pypinyin')
    for text in ('重庆发货AB-001号，🙂', '绿茶abc@例子', 'ABC123', '编号 2026/12/27'):
        old_initials = ''.join(pinyin.lazy_pinyin(text, style=pinyin.Style.FIRST_LETTER)).lower()
        full = ''.join(pinyin.lazy_pinyin(text)).lower()
        assert search_service.get_pinyin_variants(text) == (old_initials, full)


def test_pinyin_reuses_shared_titles_and_skips_unneeded_body(monkeypatch):
    calls = []
    monkeypatch.setattr(search_service, 'PINYIN_AVAILABLE', True)
    monkeypatch.setattr(search_service, 'get_pinyin_variants',
                        lambda text: calls.append(text) or ('fh', 'fahuo'))
    for i in range(10):
        assert search_service.entry_matches({'title': '发货', 'html_content': str(i)}, 'fh')
    assert calls == ['发货']
