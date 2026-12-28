"""Git 为权威的版本快照服务。

草稿 = 草稿分支上的提交（每次用户动作一次提交，内容未变时复用不产生空提交）；
版本 = 显式“存为版本”打出的不可变 tag；当前指针 = 一条 ref。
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
#: 恢复时被切走的历史提交挂在这条保留 ref 前缀下，避免被 git gc 静默清理。
SIDE_REF_PREFIX = "refs/atoms/aside"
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
            self._assert_repo_valid()
            return
        self.repo_dir.mkdir(parents=True, exist_ok=True)
        try:
            _run_git(self.repo_dir, "init", "-q", "-b", DRAFT_BRANCH, timeout_ms=self.timeout_ms)
            _run_git(self.repo_dir, "config", "user.name", "atoms", timeout_ms=self.timeout_ms)
            _run_git(self.repo_dir, "config", "user.email", "atoms@local", timeout_ms=self.timeout_ms)
            # 记录所有 ref 的 reflog：tag 一旦被强改即可从 reflog 发现（对账只报告，不自动修）。
            _run_git(
                self.repo_dir,
                "config",
                "core.logAllRefUpdates",
                "always",
                timeout_ms=self.timeout_ms,
            )
        except AppError as exc:
            raise AppError(
                error_codes.ARTIFACT_REPO_INIT_FAILED, details=exc.details
            ) from exc

    def _assert_repo_valid(self) -> None:
        """``.git`` 已存在时必须真的是本目录的仓库。

        只判断目录存在会把残缺仓库（例如只剩 ``.git/objects``）当成已初始化，
        后续写入才以 ``git_failed`` 暴露，错误码与原因都对不上。按设计仓库损坏
        不做自动重建（数据库不存正文，重建会丢内容），这里给出明确失败。
        """
        try:
            git_dir = _run_git(
                self.repo_dir, "rev-parse", "--absolute-git-dir", timeout_ms=self.timeout_ms
            )
        except AppError as exc:
            raise AppError(
                error_codes.ARTIFACT_REPO_INIT_FAILED,
                details={
                    "reason": "invalid_repo",
                    "stderr": (exc.details or {}).get("stderr", ""),
                },
            ) from exc
        if Path(git_dir).resolve() != (self.repo_dir / ".git").resolve():
            raise AppError(
                error_codes.ARTIFACT_REPO_INIT_FAILED,
                details={"reason": "invalid_repo", "stderr": ""},
            )

    def write_entry(self, html: str) -> None:
        """写唯一产物文件 src/index.html 与固定 site.json。

        用字节写入，避免 Windows 文本模式把 ``\\n`` 改写成 ``\\r\\n``：
        树摘要与提交内容必须逐字节可复现。
        """
        src_dir = self.repo_dir / "src"
        src_dir.mkdir(parents=True, exist_ok=True)
        (src_dir / "index.html").write_bytes(html.encode("utf-8"))
        (self.repo_dir / SITE_JSON_PATH).write_bytes(site_json().encode("utf-8"))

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

    def commit_draft(self) -> tuple[str, bool]:
        """把工作副本提交到草稿分支，返回 ``(commit_sha, reused)``。

        内容与当前提交完全一致（同树）时不产生空提交，直接复用 HEAD 的提交，
        并把 ``reused`` 置 True（见设计 §3.2 snapshot_reused）。
        """
        _run_git(self.repo_dir, "add", "-A", timeout_ms=self.timeout_ms)
        if self._has_staged_changes():
            _run_git(self.repo_dir, "commit", "-q", "-m", COMMIT_MESSAGE, timeout_ms=self.timeout_ms)
            return self.head_sha(), False
        return self.head_sha(), True

    def commit(self, html: str) -> tuple[str, bool]:
        """写入入口文件并提交草稿分支，返回 ``(commit_sha, reused)``；不打 tag。"""
        self.write_entry(html)
        return self.commit_draft()

    def create_tag(self, tag: str) -> str:
        """给当前提交打版本 tag，返回该提交 sha；tag 已存在时 git 直接失败（不可改写）。"""
        _run_git(self.repo_dir, "tag", tag, timeout_ms=self.timeout_ms)
        return self.tag_sha(tag)

    def restore_to(self, ref: str) -> str:
        """切到 ``ref`` 的内容：保留被切走的提交、重置草稿分支并移动当前指针。

        恢复不新建版本、不改写任何 tag；被切走的历史提交挂在保留 ref 下，
        不会被 gc 静默清理（见设计 §1.5 与 ADR-0052）。
        """
        target = self.resolve(ref)
        previous = self.head_sha()
        if previous != target:
            self.preserve_commit(previous)
        _run_git(self.repo_dir, "reset", "--hard", target, timeout_ms=self.timeout_ms)
        self.move_current_ref(target)
        return target

    def resolve(self, ref: str) -> str:
        """把 tag/ref/提交号解析成提交 sha；不存在时抛 ARTIFACT_SNAPSHOT_MISSING。"""
        result = subprocess.run(
            ["git", "-C", str(self.repo_dir), "rev-parse", "-q", "--verify", f"{ref}^{{commit}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode != 0:
            raise AppError(error_codes.ARTIFACT_SNAPSHOT_MISSING, details={"ref": ref})
        return result.stdout.strip()

    def preserve_commit(self, sha: str) -> None:
        """给一个即将被切走的提交挂保留 ref，避免分支指针移走后被 gc 清理。"""
        _run_git(self.repo_dir, "update-ref", f"{SIDE_REF_PREFIX}/{sha}", sha, timeout_ms=self.timeout_ms)

    def side_branch_shas(self) -> list[str]:
        """被恢复切走、仍保留在旁支 ref 下的提交（新→旧不保证，按引用输出）。"""
        output = _run_git(
            self.repo_dir, "for-each-ref", "--format=%(objectname)", SIDE_REF_PREFIX,
            timeout_ms=self.timeout_ms,
        )
        return [line.strip() for line in output.splitlines() if line.strip()]

    def head_sha(self) -> str:
        return _run_git(self.repo_dir, "rev-parse", "HEAD", timeout_ms=self.timeout_ms)

    def move_current_ref(self, ref: str) -> None:
        """把当前指针移到 ``ref``；``ref`` 可以是 tag 名或提交 sha。"""
        _run_git(self.repo_dir, "update-ref", CURRENT_REF, ref, timeout_ms=self.timeout_ms)

    def current_ref_sha(self) -> Optional[str]:
        """当前指针指向的提交 sha；指针不存在（如空仓库）返回 None。"""
        result = subprocess.run(
            ["git", "-C", str(self.repo_dir), "rev-parse", "-q", "--verify", CURRENT_REF],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode != 0:
            return None
        return result.stdout.strip() or None

    def is_ancestor(self, ancestor: Optional[str], descendant: Optional[str]) -> bool:
        """``ancestor`` 是否为 ``descendant`` 的祖先（用于判断提交是否在当前主线）。

        ``git merge-base --is-ancestor``：0=是祖先，1=不是，其它（引用缺失/非仓库）=False。
        """
        if not ancestor or not descendant:
            return False
        result = subprocess.run(
            ["git", "-C", str(self.repo_dir), "merge-base", "--is-ancestor", ancestor, descendant],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        return result.returncode == 0

    def list_commits(self, ref: str = DRAFT_BRANCH, limit: int = 100) -> list[dict[str, str]]:
        """列出某条线上的提交（新→旧）：``sha``/``parent_sha``/``committed_at``。

        分支尚无提交（或 ref 不存在）时返回空列表，不把空仓库当成错误。
        """
        try:
            output = _run_git(
                self.repo_dir,
                "log",
                "--format=%H%x00%P%x00%cI",
                "-n",
                str(max(1, int(limit))),
                ref,
                timeout_ms=self.timeout_ms,
            )
        except AppError:
            return []
        commits: list[dict[str, str]] = []
        for line in output.splitlines():
            if not line.strip():
                continue
            sha, _, rest = line.partition("\x00")
            parents, _, committed_at = rest.partition("\x00")
            commits.append(
                {
                    "sha": sha,
                    "parent_sha": parents.split(" ")[0] if parents else "",
                    "committed_at": committed_at,
                }
            )
        return commits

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

    def tag_reflog(self, tag: str) -> list[str]:
        """tag ref 的 reflog 提交列表（新→旧）；未开启该 ref 的 reflog 时返回空列表。

        对账用它判断 tag 是否被强改过：同一个 tag 的 reflog 里出现多个不同提交即视为被改写。
        """
        result = subprocess.run(
            ["git", "-C", str(self.repo_dir), "reflog", "show", "--format=%H", f"refs/tags/{tag}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode != 0:
            return []
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    def current_ref_points_to(self, tag: str) -> bool:
        """当前 ref 是否指向给定 tag；ref 不存在或指向别处均返回 False。"""
        return self.current_ref_sha() == self.tag_sha(tag)

    def tag_sha(self, tag: str) -> str:
        """tag 指向的提交 sha；tag 不存在时抛 ARTIFACT_COMMIT_FAILED。"""
        return _run_git(self.repo_dir, "rev-parse", f"{tag}^{{commit}}", timeout_ms=self.timeout_ms)
