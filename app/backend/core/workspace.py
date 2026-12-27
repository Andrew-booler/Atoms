"""2.0 产物工作区底座：根目录解析、目录布局、路径安全与单写者锁。

产物以 Git 为权威：每个项目一个仓库，工作区目录树是它的工作副本；
同一项目同一时刻只允许一个写者，由 ``locks/`` 下的项目锁保证。
"""

import asyncio
import hashlib
import os
import tempfile
import time
from pathlib import Path
from typing import Optional

from core import error_codes
from core.exceptions import AppError

DEFAULT_LOCK_TIMEOUT_MS = 5000


def resolve_artifact_root() -> Path:
    """解析 ARTIFACT_ROOT；缺省落在系统临时目录（开发/测试），生产必须显式指定。"""
    raw = os.environ.get("ARTIFACT_ROOT", "").strip()
    if raw:
        return Path(raw).resolve()
    return (Path(tempfile.gettempdir()) / "atoms2_artifacts").resolve()


def is_within_root(root: Path, path: Path) -> bool:
    """路径穿越防护：resolve 后必须仍位于 ARTIFACT_ROOT 内。"""
    try:
        resolved = path.resolve()
    except OSError:
        return False
    return resolved == root or root in resolved.parents


def _user_hash(user_id: str) -> str:
    return hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:16]


def user_dir(root: Path, user_id: str) -> Path:
    return root / "users" / f"u_{_user_hash(user_id)}"


def project_dir(root: Path, user_id: str, project_id: int) -> Path:
    return user_dir(root, user_id) / "projects" / f"p_{project_id}"


def project_repo_dir(root: Path, user_id: str, project_id: int) -> Path:
    return project_dir(root, user_id, project_id) / "repo"


def lock_path(root: Path, project_id: int) -> Path:
    return root / "locks" / f"p_{project_id}.lock"


class ProjectLock:
    """项目级单写者锁：文件排他锁（跨进程）+ 轮询等待，超时抛 ARTIFACT_LOCK_TIMEOUT。"""

    def __init__(self, root: Path, project_id: int, timeout_ms: int = DEFAULT_LOCK_TIMEOUT_MS):
        self._root = root
        self._project_id = project_id
        self._timeout_ms = timeout_ms
        self._lock_file = lock_path(root, project_id)
        self._fd: Optional[int] = None

    async def __aenter__(self) -> "ProjectLock":
        await self.acquire()
        return self

    async def __aexit__(self, _exc_type, _exc, _tb) -> None:
        await self.release()

    async def acquire(self) -> None:
        self._lock_file.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self._timeout_ms / 1000.0
        while True:
            try:
                fd = os.open(self._lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if time.monotonic() >= deadline:
                    raise AppError(
                        error_codes.ARTIFACT_LOCK_TIMEOUT,
                        details={"project_id": self._project_id},
                    )
                await asyncio.sleep(0.05)
                continue
            os.write(fd, f"{os.getpid()}\n".encode("utf-8"))
            self._fd = fd
            return

    async def release(self) -> None:
        if self._fd is None:
            return
        try:
            os.close(self._fd)
        finally:
            self._fd = None
        try:
            self._lock_file.unlink()
        except FileNotFoundError:
            pass
