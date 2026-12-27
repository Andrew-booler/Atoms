import hashlib

import pytest

from core import error_codes
from core.exceptions import AppError
from services.snapshot import SnapshotService, content_sha256, tree_digest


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


def test_snapshot_init_commit_tag_read(tmp_path):
    svc = SnapshotService(tmp_path / "repo")
    svc.init_repo()
    html = "<!DOCTYPE html>\n<html>\n<body>hi</body>\n</html>\n"
    commit_sha, digest = svc.commit_and_tag(html, "v1")
    assert commit_sha
    assert svc.tag_exists("v1")
    assert svc.current_ref_points_to("v1")
    assert svc.read_entry("v1") == html
    assert tree_digest(svc.read_tree("v1")) == digest


def test_snapshot_read_workspace_entry(tmp_path):
    svc = SnapshotService(tmp_path / "repo")
    svc.init_repo()
    html = "<html><body>draft</body></html>"
    svc.write_entry(html)
    assert svc.read_entry() == html


def test_read_entry_missing_raises(tmp_path):
    svc = SnapshotService(tmp_path / "repo")
    svc.init_repo()
    with pytest.raises(AppError) as exc_info:
        svc.read_entry()
    assert exc_info.value.code == error_codes.ARTIFACT_SNAPSHOT_MISSING
