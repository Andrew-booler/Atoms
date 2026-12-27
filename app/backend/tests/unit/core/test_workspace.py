import asyncio
import hashlib

import pytest

from core import error_codes
from core.exceptions import AppError
from core.workspace import (
    ProjectLock,
    is_within_root,
    project_dir,
    project_repo_dir,
    resolve_artifact_root,
    user_dir,
)


def test_resolve_artifact_root_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    assert resolve_artifact_root() == (tmp_path / "artifacts").resolve()


def test_resolve_artifact_root_default(monkeypatch):
    monkeypatch.delenv("ARTIFACT_ROOT", raising=False)
    assert resolve_artifact_root().name == "atoms2_artifacts"


def test_is_within_root(tmp_path):
    root = tmp_path / "root"
    assert is_within_root(root, root / "users")
    assert not is_within_root(root, tmp_path / "outside")


def test_user_dir_hash(tmp_path):
    directory = user_dir(tmp_path, "alice")
    assert directory.name == f"u_{hashlib.sha256(b'alice').hexdigest()[:16]}"


def test_project_dir_and_repo(tmp_path):
    directory = project_dir(tmp_path, "alice", 42)
    assert directory.name == "p_42"
    assert project_repo_dir(tmp_path, "alice", 42) == directory / "repo"


async def test_project_lock_serializes_concurrent_writers(tmp_path):
    counter = 0

    async def writer():
        nonlocal counter
        async with ProjectLock(tmp_path, 1, timeout_ms=5000):
            value = counter
            await asyncio.sleep(0.01)
            counter = value + 1

    await asyncio.gather(*(writer() for _ in range(5)))
    assert counter == 5


async def test_project_lock_times_out(tmp_path):
    first = ProjectLock(tmp_path, 1, timeout_ms=5000)
    await first.acquire()
    try:
        second = ProjectLock(tmp_path, 1, timeout_ms=100)
        with pytest.raises(AppError) as exc_info:
            await second.acquire()
        assert exc_info.value.code == error_codes.ARTIFACT_LOCK_TIMEOUT
    finally:
        await first.release()
