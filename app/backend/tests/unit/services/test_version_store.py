"""版本层写入单测：版本号按确认序递增，tag 打出后永不被改写。"""
from types import SimpleNamespace

import pytest

from core import error_codes
from core.exceptions import AppError
from services import version_store
from services.snapshot import SnapshotService


def _service(tmp_path) -> SnapshotService:
    svc = SnapshotService(tmp_path / "repo")
    svc.init_repo()
    return svc


def test_tag_name_uses_confirmed_no():
    assert version_store.tag_name(3) == "v3"


def test_save_version_requires_commit(tmp_path):
    svc = _service(tmp_path)
    version = SimpleNamespace(id=7, internal_version_no=1, confirmed_no=None, commit_sha=None, tag=None)
    with pytest.raises(AppError) as exc_info:
        version_store.save_version(svc, version, 1)
    assert exc_info.value.code == error_codes.ARTIFACT_SNAPSHOT_MISSING
    assert svc.list_tags() == []


def test_save_version_names_tag_by_confirmation_order_not_draft_no(tmp_path):
    """第 7 条草稿提交第一次存为版本：版本号 v1，不沿用草稿行号。"""
    svc = _service(tmp_path)
    commit_sha, _ = svc.commit("<html>first</html>")
    version = SimpleNamespace(id=1, internal_version_no=7, confirmed_no=None, commit_sha=commit_sha, tag=None)

    saved = version_store.save_version(svc, version, 1)

    assert saved == {
        "tag": "v1",
        "commit_sha": commit_sha,
        "status": version_store.STATUS_CREATED,
        "confirmed_no": 1,
    }
    assert svc.tag_sha("v1") == commit_sha
    assert svc.current_ref_points_to("v1")


def test_save_version_is_idempotent_for_same_commit(tmp_path):
    svc = _service(tmp_path)
    commit_sha, _ = svc.commit("<html>first</html>")
    version = SimpleNamespace(id=1, internal_version_no=1, confirmed_no=None, commit_sha=commit_sha, tag=None)
    version_store.save_version(svc, version, 1)
    version.tag = "v1"
    version.confirmed_no = 1

    again = version_store.save_version(svc, version, 2)

    assert again["status"] == version_store.STATUS_REUSED
    assert again["confirmed_no"] == 1
    assert svc.tag_sha("v1") == commit_sha


def test_save_version_refuses_to_move_existing_tag(tmp_path):
    svc = _service(tmp_path)
    original, _ = svc.commit("<html>original</html>")
    version = SimpleNamespace(id=1, internal_version_no=1, confirmed_no=None, commit_sha=original, tag=None)
    version_store.save_version(svc, version, 1)

    rewritten, _ = svc.commit("<html>rewritten</html>")
    version.tag = "v1"
    version.confirmed_no = 1
    version.commit_sha = rewritten
    with pytest.raises(AppError) as exc_info:
        version_store.save_version(svc, version, 1)

    assert exc_info.value.code == error_codes.ARTIFACT_TAG_IMMUTABLE
    # 旧 tag 原样保留，没有被移到新提交。
    assert svc.tag_sha("v1") == original


def test_save_version_skips_tag_name_occupied_by_legacy_tag(tmp_path):
    """旧口径遗留的 v1 占用了名字：顺延到 v2，绝不移动已有 tag。"""
    svc = _service(tmp_path)
    legacy_commit, _ = svc.commit("<html>legacy</html>")
    svc.create_tag("v1")

    new_commit, _ = svc.commit("<html>new</html>")
    version = SimpleNamespace(id=2, internal_version_no=2, confirmed_no=None, commit_sha=new_commit, tag=None)

    saved = version_store.save_version(svc, version, 1)

    assert saved["tag"] == "v2"
    assert saved["confirmed_no"] == 2
    assert svc.tag_sha("v1") == legacy_commit
    assert svc.tag_sha("v2") == new_commit
