"""Git 为权威的版本快照服务。

版本 = 不可变 tag；当前版本 = 一条 ref；草稿 = 固定草稿分支。
数据库只存目录、指针与审计元数据，正文从这里读回（见产物工作区与版本快照设计）。
"""

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from core import error_codes
from core.exceptions import AppError

DRAFT_BRANCH = "draft"
CURRENT_REF = "refs/atoms/current"
ENTRY_PATH = "src/index.html"
SITE_JSON_PATH = "site.json"
COMMIT_MESSAGE = "atoms artifact"
GIT_TIMEOUT_MS = 5000

#: 禁用的钩子目录：指向不存在的路径，git 找不到钩子即不执行任何钩子。
_NO_HOOKS_DIR = str(Path(tempfile.gettempdir()) / "atoms_nohooks")


def content_sha256(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def tree_digest(files: dict[str, bytes]) -> str:
    """树摘要：按相对路径排序，逐文件取内容 sha256，再对 ``path:hash`` 列表整体取 sha256。"""
    lines = []
    for path in sorted(files):
        digest = hashlib.sha256(files[path]).hexdigest()
        lines.append(f"{path}:{digest}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def site_json() -> str:
    return json.dumps({"schema": 1, "entry": ENTRY_PATH, "kind": "static_html"}, ensure_ascii=False)


def _run_git(repo_dir: Path, *args: str, timeout_ms: int = GIT_TIMEOUT_MS, strip: bool = True) -> str:
    """执行单条 git 命令：argv 传参、固定环境、禁用钩子，超时与失败统一为 AppError。

    ``strip=False`` 用于读取文件正文（如 ``git show``），保留原始字节对应的换行。
    """
    env = os.environ.copy()
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    env.pop("GIT_INDEX_FILE", None)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    command = [
        "git",
        "-c",
        f"core.hooksPath={_NO_HOOKS_DIR}",
        "-c",
        "core.autocrlf=false",
        "-C",
        str(repo_dir),
        *args,
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=timeout_ms / 1000.0,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AppError(
            error_codes.ARTIFACT_COMMIT_FAILED, details={"reason": "git_timeout"}
        ) from exc
    if result.returncode != 0:
        raise AppError(
            error_codes.ARTIFACT_COMMIT_FAILED,
            details={"reason": "git_failed", "stderr": (result.stderr or "").strip()[:200]},
        )
    return result.stdout.strip() if strip else result.stdout


class SnapshotService:
    """每项目一个 Git 仓库的读写与版本推进。"""

    def __init__(self, repo_dir: Path, timeout_ms: int = GIT_TIMEOUT_MS):
        self.repo_dir = repo_dir
        self.timeout_ms = timeout_ms

    def init_repo(self) -> None:
        if (self.repo_dir / ".git").exists():
            return
        self.repo_dir.mkdir(parents=True, exist_ok=True)
        try:
            _run_git(self.repo_dir, "init", "-q", "-b", DRAFT_BRANCH, timeout_ms=self.timeout_ms)
            _run_git(self.repo_dir, "config", "user.name", "atoms", timeout_ms=self.timeout_ms)
            _run_git(self.repo_dir, "config", "user.email", "atoms@local", timeout_ms=self.timeout_ms)
        except AppError as exc:
            raise AppError(
                error_codes.ARTIFACT_REPO_INIT_FAILED, details=exc.details
            ) from exc

    def write_entry(self, html: str) -> None:
        """写唯一产物文件 src/index.html 与固定 site.json。"""
        src_dir = self.repo_dir / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "index.html").write_text(html, encoding="utf-8")
        (self.repo_dir / SITE_JSON_PATH).write_text(site_json(), encoding="utf-8")

    def _has_staged_changes(self) -> bool:
        """暂存区是否有变更（git diff --cached --quiet：0=无差异，1=有差异）。"""
        env = os.environ.copy()
        env.pop("GIT_DIR", None)
        env.pop("GIT_WORK_TREE", None)
        env.pop("GIT_INDEX_FILE", None)
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        result = subprocess.run(
            [
                "git",
                "-c",
                f"core.hooksPath={_NO_HOOKS_DIR}",
                "-c",
                "core.autocrlf=false",
                "-C",
                str(self.repo_dir),
                "diff",
                "--cached",
                "--quiet",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=self.timeout_ms / 1000.0,
            check=False,
        )
        return result.returncode != 0

    def commit_draft(self) -> str:
        """把工作副本提交到草稿分支，返回 commit_sha。

        内容与当前提交完全一致（同树）时不产生空提交，直接复用 HEAD 的提交，
        由版本行通过 tag 绑定同一提交（见设计 §3.2 snapshot_reused）。
        """
        _run_git(self.repo_dir, "add", "-A", timeout_ms=self.timeout_ms)
        if self._has_staged_changes():
            _run_git(self.repo_dir, "commit", "-q", "-m", COMMIT_MESSAGE, timeout_ms=self.timeout_ms)
        return self.head_sha()

    def create_tag(self, tag: str) -> None:
        _run_git(self.repo_dir, "tag", tag, timeout_ms=self.timeout_ms)

    def force_tag(self, tag: str) -> None:
        """把已存在的 tag 重写到 HEAD（仅用于验收修复在推进前重写草稿快照）。"""
        _run_git(self.repo_dir, "tag", "-f", tag, timeout_ms=self.timeout_ms)

    def head_sha(self) -> str:
        return _run_git(self.repo_dir, "rev-parse", "HEAD", timeout_ms=self.timeout_ms)

    def move_current_ref(self, tag: str) -> None:
        _run_git(self.repo_dir, "update-ref", CURRENT_REF, tag, timeout_ms=self.timeout_ms)

    def commit_and_tag(self, html: str, tag: str) -> tuple[str, str]:
        """写入 → 提交草稿分支 → 打 tag → 移当前 ref，返回 (commit_sha, tree_digest)。"""
        self.write_entry(html)
        commit_sha = self.commit_draft()
        self.create_tag(tag)
        self.move_current_ref(tag)
        files = self.read_tree(tag)
        return commit_sha, tree_digest(files)

    def read_tree(self, ref: Optional[str] = None) -> dict[str, bytes]:
        """读取仓库内全部文件内容；ref 为空时读工作区，否则读该 tag/ref 的树。"""
        if ref is None:
            files: dict[str, bytes] = {}
            for path in (ENTRY_PATH, SITE_JSON_PATH):
                target = self.repo_dir / path
                if target.is_file():
                    files[path] = target.read_bytes()
            return files
        listing = _run_git(self.repo_dir, "ls-tree", "-r", "--name-only", ref, timeout_ms=self.timeout_ms)
        files = {}
        for path in listing.splitlines():
            path = path.strip()
            if not path:
                continue
            content = _run_git(
                self.repo_dir, "show", f"{ref}:{path}", timeout_ms=self.timeout_ms, strip=False
            )
            files[path] = content.encode("utf-8")
        return files

    def read_entry(self, ref: Optional[str] = None) -> str:
        """读取入口文件内容；ref 为空读工作区，否则从该 tag/ref 物化。"""
        if ref is None:
            target = self.repo_dir / ENTRY_PATH
            if not target.is_file():
                raise AppError(error_codes.ARTIFACT_SNAPSHOT_MISSING)
            return target.read_text(encoding="utf-8")
        return _run_git(
            self.repo_dir, "show", f"{ref}:{ENTRY_PATH}", timeout_ms=self.timeout_ms, strip=False
        )

    def tag_exists(self, tag: str) -> bool:
        result = subprocess.run(
            ["git", "-C", str(self.repo_dir), "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        return result.returncode == 0

    def list_tags(self) -> list[str]:
        """仓库内全部 tag（按名称排序），用于与数据库对账。"""
        output = _run_git(self.repo_dir, "tag", "--list", timeout_ms=self.timeout_ms)
        return [line.strip() for line in output.splitlines() if line.strip()]

    def current_ref_points_to(self, tag: str) -> bool:
        """当前 ref 是否指向给定 tag；ref 不存在或指向别处均返回 False。"""
        result = subprocess.run(
            ["git", "-C", str(self.repo_dir), "rev-parse", "-q", "--verify", CURRENT_REF],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode != 0:
            return False
        return result.stdout.strip() == self._tag_sha(tag)

    def _tag_sha(self, tag: str) -> str:
        return _run_git(self.repo_dir, "rev-parse", f"{tag}^{{commit}}", timeout_ms=self.timeout_ms)
