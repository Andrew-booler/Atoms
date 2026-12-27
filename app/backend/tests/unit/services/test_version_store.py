"""版本层写入单测：只有显式“存为版本”才打 tag，且 tag 永不被改写。"""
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


def test_tag_name_uses_version_no():
    assert version_store.tag_name(3) == "v3"


def test_save_version_requires_commit(tmp_path):
    svc = _service(tmp_path)
    version = SimpleNamespace(id=7, version_no=1, commit_sha=None, tag=None)
    with pytest.raises(AppError) as exc_info:
        version_store.save_version(svc, version)
    assert exc_info.value.code == error_codes.ARTIFACT_SNAPSHOT_MISSING
    assert svc.list_tags() == []


def test_save_version_creates_immutable_tag_and_moves_current_ref(tmp_path):
    svc = _service(tmp_path)
    commit_sha, _ = svc.commit("<html>first</html>")
    version = SimpleNamespace(id=1, version_no=2, commit_sha=commit_sha, tag=None)

    saved = version_store.save_version(svc, version)

    assert saved == {"tag": "v2", "commit_sha": commit_sha, "status": version_store.STATUS_CREATED}
    assert svc.tag_sha("v2") == commit_sha
    assert svc.current_ref_points_to("v2")


def test_save_version_is_idempotent_for_same_commit(tmp_path):
    svc = _service(tmp_path)
    commit_sha, _ = svc.commit("<html>first</html>")
    version = SimpleNamespace(id=1, version_no=1, commit_sha=commit_sha, tag=None)
    version_store.save_version(svc, version)
    version.tag = "v1"

    again = version_store.save_version(svc, version)

    assert again["status"] == version_store.STATUS_REUSED
    assert svc.tag_sha("v1") == commit_sha


def test_save_version_refuses_to_move_existing_tag(tmp_path):
    svc = _service(tmp_path)
    original, _ = svc.commit("<html>original</html>")
    version = SimpleNamespace(id=1, version_no=1, commit_sha=original, tag=None)
    version_store.save_version(svc, version)

    rewritten, _ = svc.commit("<html>rewritten</html>")
    version.tag = "v1"
    version.commit_sha = rewritten
    with pytest.raises(AppError) as exc_info:
        version_store.save_version(svc, version)

    assert exc_info.value.code == error_codes.ARTIFACT_TAG_IMMUTABLE
    # 旧 tag 原样保留，没有被移到新提交。
    assert svc.tag_sha("v1") == original
