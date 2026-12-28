import hashlib
import subprocess

import pytest

from core import error_codes
from core.exceptions import AppError
from services.snapshot import SnapshotService, content_sha256, tree_digest


def _service(tmp_path) -> SnapshotService:
    svc = SnapshotService(tmp_path / "repo")
    svc.init_repo()
    return svc


def test_content_sha256():
    assert content_sha256("abc") == hashlib.sha256(b"abc").hexdigest()


def test_tree_digest_same_content_same_digest():
    files = {"src/index.html": b"<html></html>", "site.json": b"{}"}
    assert tree_digest(files) == tree_digest(dict(files))


def test_tree_digest_different_content_different_digest():
    assert tree_digest({"src/index.html": b"<html>a</html>"}) != tree_digest(
        {"src/index.html": b"<html>b</html>"}
    )


def test_tree_digest_order_independent():
    files = {"src/index.html": b"x", "site.json": b"y"}
    reversed_files = {"site.json": b"y", "src/index.html": b"x"}
    assert tree_digest(files) == tree_digest(reversed_files)


def test_commit_creates_draft_commit_without_tag(tmp_path):
    svc = _service(tmp_path)
    html = "<!DOCTYPE html>\n<html>\n<body>hi</body>\n</html>\n"
    commit_sha, reused = svc.commit(html)
    assert commit_sha
    assert reused is False
    # 草稿层提交不打 tag：版本 tag 只在显式“存为版本”时创建。
    assert svc.list_tags() == []
    assert svc.read_entry(commit_sha) == html
    assert tree_digest(svc.read_tree(commit_sha)) == tree_digest(svc.read_tree())


def test_commit_unchanged_content_reuses_commit(tmp_path):
    svc = _service(tmp_path)
    first, reused = svc.commit("<html>same</html>")
    again, reused_again = svc.commit("<html>same</html>")
    assert reused is False
    assert again == first
    assert reused_again is True

    changed, reused_changed = svc.commit("<html>changed</html>")
    assert changed != first
    assert reused_changed is False
    assert svc.read_entry(changed) == "<html>changed</html>"


def test_init_repo_rejects_existing_invalid_git_dir(tmp_path):
    """残缺 .git 不能被当成已初始化；按设计不自动重建，给出明确错误。"""
    repo = tmp_path / "repo"
    (repo / ".git" / "objects").mkdir(parents=True)

    with pytest.raises(AppError) as info:
        SnapshotService(repo).init_repo()

    assert info.value.code == error_codes.ARTIFACT_REPO_INIT_FAILED
    assert info.value.details["reason"] == "invalid_repo"
    assert (repo / ".git" / "objects").is_dir()


def test_create_tag_is_explicit_and_immutable(tmp_path):
    svc = _service(tmp_path)
    first, _ = svc.commit("<html>v1</html>")
    assert svc.create_tag("v1") == first
    assert svc.tag_exists("v1")
    assert svc.tag_sha("v1") == first

    # 同一 tag 再打一次直接失败，不会把已有 tag 移到新提交。
    second, _ = svc.commit("<html>v2</html>")
    with pytest.raises(AppError):
        svc.create_tag("v1")
    assert svc.tag_sha("v1") == first
    assert second != first


def test_restore_to_is_revertible_and_keeps_abandoned_commit(tmp_path):
    svc = _service(tmp_path)
    old, _ = svc.commit("<html>old</html>")
    svc.move_current_ref(old)
    newer, _ = svc.commit("<html>new</html>")
    svc.move_current_ref(newer)

    restored = svc.restore_to(old)
    assert restored == old
    assert svc.read_entry(restored) == "<html>old</html>"
    assert svc.current_ref_sha() == old
    # 恢复没有删除历史：被切走的提交挂在保留 ref 下，且不在当前主线上。
    assert newer in svc.side_branch_shas()
    assert svc.is_ancestor(newer, restored) is False

    # 撤销：按记录的恢复前指针再切回去，内容与指针都回到恢复前。
    undone = svc.restore_to(newer)
    assert undone == newer
    assert svc.read_entry(undone) == "<html>new</html>"
    assert svc.current_ref_sha() == newer


def test_is_ancestor_distinguishes_side_branch(tmp_path):
    svc = _service(tmp_path)
    base, _ = svc.commit("<html>base</html>")
    abandoned, _ = svc.commit("<html>branch</html>")
    svc.restore_to(base)
    revived, _ = svc.commit("<html>revived</html>")

    assert svc.is_ancestor(base, revived) is True
    assert svc.is_ancestor(abandoned, revived) is False
    assert abandoned in svc.side_branch_shas()
    # 空引用一律按旁支处理，不把“查不到”当成在主线上。
    assert svc.is_ancestor(None, revived) is False
    assert svc.is_ancestor(abandoned, None) is False


def test_list_commits_returns_newest_first(tmp_path):
    svc = _service(tmp_path)
    first, _ = svc.commit("<html>1</html>")
    second, _ = svc.commit("<html>2</html>")

    commits = svc.list_commits(limit=10)
    assert [item["sha"] for item in commits] == [second, first]
    assert commits[0]["parent_sha"] == first
    assert commits[0]["committed_at"]


def test_list_commits_empty_before_first_commit(tmp_path):
    assert _service(tmp_path).list_commits() == []


def test_tag_reflog_exposes_forced_rewrite(tmp_path):
    svc = _service(tmp_path)
    original, _ = svc.commit("<html>v1</html>")
    svc.create_tag("v1")
    rewritten, _ = svc.commit("<html>v1-rewritten</html>")
    # 用原生 git 模拟“有人绕过服务强改 tag”。
    subprocess.run(
        ["git", "-C", str(svc.repo_dir), "tag", "-f", "v1", rewritten],
        check=True,
        capture_output=True,
    )

    assert svc.tag_sha("v1") == rewritten
    assert set(svc.tag_reflog("v1")) == {original, rewritten}


def test_read_entry_missing_raises(tmp_path):
    svc = _service(tmp_path)
    with pytest.raises(AppError) as exc_info:
        svc.read_entry()
    assert exc_info.value.code == error_codes.ARTIFACT_SNAPSHOT_MISSING
