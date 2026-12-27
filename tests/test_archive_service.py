import json
import zipfile

import pytest

from services.archive_service import (
    empty_trash_dir,
    export_backup_zip,
    import_backup_zip,
    inspect_backup_zip,
    list_backup_files,
    list_trash_files,
    restore_trash_file,
    trash_backup_file,
)
from services.data_store import DataValidationError, build_document
from services.import_service import IMPORT_CONFLICT_APPEND


def test_export_and_import_full_zip_preserves_media_and_handles_conflicts(tmp_path):
    src_media = tmp_path / 'src_media'
    (src_media / 'images').mkdir(parents=True)
    (src_media / 'files').mkdir(parents=True)
    (src_media / 'images' / 'pic.png').write_bytes(b'png-bytes')
    (src_media / 'files' / 'doc.txt').write_text('hello-doc', encoding='utf-8')
    (src_media / 'files' / 'unused.txt').write_text('unused', encoding='utf-8')

    doc = build_document(
        {
            '客服': [
                {
                    'title': '图文',
                    'html_content': '<p><img src="images/pic.png" /><a href="files/doc.txt">doc.txt</a></p>',
                    'tags': ['资料'],
                }
            ]
        },
        ['客服'],
        {'ai_api_key': 'test-plaintext', 'ai_api_key_dpapi': 'test-protected', 'ai_model': 'demo'},
    )
    zip_path = tmp_path / 'backup.zip'
    count = export_backup_zip(zip_path, doc, src_media)
    assert count == 2

    # 仅打包被引用的媒体
    with zipfile.ZipFile(zip_path, 'r') as zf:
        assert json.loads(zf.read('Date.json'))['settings'] == {'ai_model': 'demo'}
        assert sorted(zf.namelist()) == [
            'Date.json',
            'media_files/files/doc.txt',
            'media_files/images/pic.png',
        ]

    # 目标目录已有同名但不同内容的 pic.png，应自动重命名并重写引用
    dst_media = tmp_path / 'dst_media'
    (dst_media / 'images').mkdir(parents=True)
    (dst_media / 'images' / 'pic.png').write_bytes(b'other-bytes')

    merged_data, merged_order, _, conflicts, copied = import_backup_zip(
        zip_path,
        {'客服': [{'html_content': '<p>旧条</p>', 'tags': []}]},
        ['客服'],
        dst_media,
        IMPORT_CONFLICT_APPEND,
    )
    assert conflicts == ['客服']
    assert copied == 2
    assert merged_order == ['客服']
    imported_html = merged_data['客服'][1]['html_content']
    assert 'images/pic_1.png' in imported_html
    assert (dst_media / 'images' / 'pic_1.png').read_bytes() == b'png-bytes'
    assert (dst_media / 'files' / 'doc.txt').read_text(encoding='utf-8') == 'hello-doc'


def test_zip_import_rejects_path_traversal(tmp_path):
    evil_zip = tmp_path / 'evil.zip'
    with zipfile.ZipFile(evil_zip, 'w') as zf:
        zf.writestr('Date.json', json.dumps({'schema_version': 1, 'data': {}, 'group_order': [], 'settings': {}}))
        zf.writestr('media_files/images/../../escape.txt', 'bad')

    with pytest.raises(DataValidationError, match='非法媒体路径'):
        inspect_backup_zip(evil_zip, tmp_path / 'media')


def test_backup_listing_and_trash_restore_and_empty(tmp_path):
    backup_dir = tmp_path / 'backup'
    backup_dir.mkdir()
    (backup_dir / 'Date_backup_20261202_100000.json').write_text('{}', encoding='utf-8')
    assert len(list_backup_files(backup_dir)) == 1

    trash_dir = tmp_path / 'media_trash'
    batch = trash_dir / '清理_1' / 'files'
    batch.mkdir(parents=True)
    trashed = batch / 'old.txt'
    trashed.write_text('recover-me', encoding='utf-8')

    items = list_trash_files(trash_dir)
    assert len(items) == 1
    media_dir = tmp_path / 'media_files'
    new_rel, dest_abs = restore_trash_file(items[0]['path'], items[0]['rel_path'], media_dir)
    assert new_rel == 'files/old.txt'
    assert open(dest_abs, encoding='utf-8').read() == 'recover-me'

    (batch / 'drop.txt').write_text('bye', encoding='utf-8')
    assert empty_trash_dir(trash_dir) == 1
    assert list_trash_files(trash_dir) == []


def test_trashing_one_backup_keeps_other_files_and_existing_deleted_copies(tmp_path):
    root = tmp_path / 'backup'
    root.mkdir()
    selected = root / 'selected.json'
    other = root / 'other.json'
    selected.write_bytes(b'first')
    other.write_bytes(b'other')

    first = trash_backup_file(root, selected.name)
    assert [item['name'] for item in list_backup_files(root)] == [other.name]
    selected.write_bytes(b'second')
    second = trash_backup_file(root, selected.name)
    assert first.read_bytes() == b'first' and second.read_bytes() == b'second'
    assert second.is_relative_to(first.parent) and second != first
    assert other.read_bytes() == b'other'
    with pytest.raises(ValueError):
        trash_backup_file(root, '../outside.json')


def test_export_plan_scans_once_and_preserves_target_when_file_changes(tmp_path, monkeypatch):
    from services import archive_service as archive
    media = tmp_path / 'media'
    (media / 'files').mkdir(parents=True)
    path = media / 'files' / 'doc.txt'
    path.write_bytes(b'old')
    target = tmp_path / 'backup.zip'
    target.write_bytes(b'previous')
    html = '<a href="files/doc.txt">文档</a>' * 30 + '<img src="images/missing.png">'
    doc = build_document({'组': [{'html_content': html}]}, ['组'], {'ai_api_key': 'sample'})
    resolve = archive.resolve_media_path
    calls = []
    monkeypatch.setattr(archive, 'resolve_media_path',
                        lambda base, rel, **kw: calls.append(rel) or resolve(base, rel, **kw))
    plan = archive.prepare_backup_zip(doc, media)
    assert plan.missing == ('images/missing.png',)
    assert json.loads(plan.payload)['settings'] == {}
    with pytest.raises(DataValidationError, match='缺少'):
        archive.write_backup_zip(target, plan)
    path.write_bytes(b'replaced')
    with pytest.raises(DataValidationError, match='变化'):
        archive.write_backup_zip(target, plan, allow_missing=True)
    assert calls == ['files/doc.txt', 'images/missing.png']
    assert target.read_bytes() == b'previous' and not list(tmp_path.glob('.zip_export_*'))
    plan = archive.prepare_backup_zip(doc, media)
    assert archive.write_backup_zip(target, plan, allow_missing=True) == 1
    with zipfile.ZipFile(target) as zf:
        assert zf.read('media_files/files/doc.txt') == b'replaced'
