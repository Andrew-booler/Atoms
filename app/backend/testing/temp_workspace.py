"""测试临时工作区的唯一入口：单一根目录、按用例划分、永久删除且失败可见。

约定（见 docs/工程规范/测试组织与覆盖.md §9）：

- 所有测试临时目录收敛到 ``ATOMS_TEST_TMP_ROOT``（默认 ``%TEMP%\\atoms-tests``），
  不再散落成 ``atoms2_art_<随机>`` 这类各自为政的根。
- 每个 pytest 进程一个 ``session-<pid>`` 目录，其下按用途分层：
  ``artifacts/``（ARTIFACT_ROOT）、``sandbox/``（SANDBOX_ROOT）、
  ``cases/``（按用例建子目录）、``git-template/``（空 Git 模板）、``playwright-tmp/``。
- 产物根在会话内**复用**：项目仓库只在第一次用到时建一次，用例之间用
  ``reset_artifact_root`` 原地重置内容（清空工作副本与全部 ref），不再每例
  新建 Git 仓库再整棵删除——删一棵默认模板的 ``.git`` 是 40+ 个条目，全部
  会被系统删除拦截层记进回收站，这是回收站里数万条小文件的主要来源。
- 删除一律走 Win32 删除语义（``os.unlink`` / ``os.rmdir``，等价 ``rd /s /q``），
  不调用回收站 API；Windows 只读文件先解除只读位；失败重试后抛错，不静默吞。
"""

import os
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path

#: 覆盖默认根（例如 CI 上指到大容量盘）。
TEST_ROOT_ENV = "ATOMS_TEST_TMP_ROOT"
_ROOT_NAME = "atoms-tests"
_SESSION_PREFIX = "session-"
_ARTIFACTS_NAME = "artifacts"
_LOCK_NAME = "artifacts.lock"
#: 产物复用目录的体积上限：超过就整体重建，避免跨运行复用无限膨胀。
_ARTIFACTS_MAX_BYTES = 256 * 1024 * 1024
#: 删除重试次数：Windows 上杀毒/索引服务会短暂占用刚写出的文件。
_DELETE_ATTEMPTS = 3
_GIT_TIMEOUT_S = 30
#: 重置后必须清掉的仓库元数据（都可再生成；ref 文件由 update-ref -d 处理）。
_REPO_METADATA = ("index", "ORIG_HEAD", "COMMIT_EDITMSG", "packed-refs")
#: 本次进程实际使用的产物根（只解析一次，避免重复抢锁）。
_artifacts_cache: Path | None = None


def test_root() -> Path:
    """测试临时根：``ATOMS_TEST_TMP_ROOT`` 优先，默认 ``%TEMP%\\atoms-tests``。"""
    raw = os.environ.get(TEST_ROOT_ENV, "").strip()
    root = Path(raw) if raw else Path(tempfile.gettempdir()) / _ROOT_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root


def current_session_path() -> Path:
    """当前进程的会话根路径（不创建目录）。"""
    return test_root() / f"{_SESSION_PREFIX}{os.getpid()}"


def session_root() -> Path:
    """当前 pytest 进程的会话根；首次调用时清理已退出进程遗留的会话目录。"""
    root = current_session_path()
    if not root.exists():
        purge_stale_sessions()
    root.mkdir(parents=True, exist_ok=True)
    return root


def session_subdir(name: str) -> Path:
    """会话根下的固定子目录（artifacts / sandbox / playwright-tmp 等）。"""
    path = session_root() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def git_template_dir() -> Path:
    """空 Git 模板目录：``git init`` 因此不再写入 13 个 ``hooks/*.sample``。

    只去掉模板钩子（产品约定 ``core.hooksPath`` 已指向不存在的路径），
    不改变仓库语义；单个仓库条目数从 42 降到 24。
    """
    return session_subdir("git-template")


def case_dir(case_id: str) -> Path:
    """按用例建子目录；同一进程内重跑同名用例时追加序号，保证互不覆盖。"""
    cases = session_subdir("cases")
    slug = "".join(ch if ch.isalnum() or ch in "-_." else "-" for ch in case_id).strip("-")[:80] or "case"
    path = cases / slug
    index = 1
    while path.exists():
        index += 1
        path = cases / f"{slug}__{index}"
    path.mkdir(parents=True)
    return path


def artifacts_root() -> Path:
    """``ARTIFACT_ROOT``：跨运行复用的产物根，避免每次运行重建又整棵删除项目仓库。

    复用的是仓库**骨架与对象库**：ref、index、工作副本每例被原地重置（见
    ``reset_artifact_root``），所以跨运行不会带进上一轮的可见状态。同一时刻只允许
    一个进程使用共享根，抢不到锁（有另一个测试进程在跑）时退回本进程独占的目录。
    """
    global _artifacts_cache
    if _artifacts_cache is not None:
        return _artifacts_cache
    shared = test_root() / _ARTIFACTS_NAME
    lock = test_root() / _LOCK_NAME
    if not _acquire_lock(lock):
        fallback = session_subdir("artifacts")
        print(f"[atoms-tests] 产物根已被另一个测试进程占用，本次改用进程级目录：{fallback}")
        _artifacts_cache = fallback
        return fallback
    _trim_artifacts(shared)
    shared.mkdir(parents=True, exist_ok=True)
    _artifacts_cache = shared
    return shared


def purge_stale_sessions() -> None:
    """删除上次运行（进程已退出）遗留的会话目录，避免临时根无限增长。"""
    current = current_session_path()
    for path in test_root().glob(f"{_SESSION_PREFIX}*"):
        if path == current or not path.is_dir():
            continue
        if not _pid_alive(_session_pid(path)):
            remove_tree(path)


def cleanup_session() -> None:
    """会话结束：永久删除会话目录并释放产物根锁（失败抛出，不静默）。"""
    remove_tree(current_session_path())
    lock = test_root() / _LOCK_NAME
    if lock.exists() and _lock_pid(lock) == os.getpid():
        remove_tree(lock)


def _acquire_lock(lock: Path) -> bool:
    """抢产物根独占锁：已有活进程持锁返回 False，死进程遗留的锁直接接管。"""
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if _pid_alive(_lock_pid(lock)):
                return False
            remove_tree(lock)
            continue
        os.write(fd, str(os.getpid()).encode("utf-8"))
        os.close(fd)
        return True
    return False


def _lock_pid(lock: Path) -> int:
    try:
        text = lock.read_text(encoding="utf-8").strip()
    except OSError:
        return -1
    return int(text) if text.isdigit() else -1


def _trim_artifacts(path: Path) -> None:
    """复用目录超上限时整体重建：只删一次，好过每轮运行都重建又整棵删除仓库。"""
    if not path.exists():
        return
    total = 0
    for current, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(current, name))
            except OSError:
                continue
    if total > _ARTIFACTS_MAX_BYTES:
        print(
            f"[atoms-tests] 产物复用目录已达 {total // (1024 * 1024)}MB"
            f"（上限 {_ARTIFACTS_MAX_BYTES // (1024 * 1024)}MB），整体删除后重建"
        )
        remove_tree(path)


def remove_tree(path: Path) -> None:
    """幂等永久删除：路径不存在直接返回；只读先解除；失败重试后抛 ``OSError``。"""
    path = Path(path)
    if not path.exists() and not path.is_symlink():
        return
    last_error: Exception | None = None
    is_dir = path.is_dir() and not path.is_symlink()
    for attempt in range(_DELETE_ATTEMPTS):
        try:
            _make_writable(path)
            # 目录用 shutil.rmtree（逐项 DeleteFile / RemoveDirectory），文件用 os.unlink；
            # 两者都是 Win32 删除语义，等价 rd /s /q，不经过回收站。不传 ignore_errors，
            # 删除失败必须冒出来。
            if is_dir:
                shutil.rmtree(path)
            else:
                os.unlink(path)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            last_error = exc
            time.sleep(0.05 * (attempt + 1))
    raise OSError(f"测试临时目录删除失败（已尝试 {_DELETE_ATTEMPTS} 次）：{path}") from last_error


def project_repos(root: Path) -> list[Path]:
    """产物根下已存在的项目仓库（``users/u_*/projects/p_*/repo``）。"""
    users = Path(root) / "users"
    if not users.is_dir():
        return []
    return sorted(path for path in users.glob("*/projects/*/repo") if (path / ".git").is_dir())


def reset_artifact_root(root: Path) -> None:
    """把 ``ARTIFACT_ROOT`` 恢复成会话初始状态：项目仓库原地重置，其余内容永久删除。

    幂等：根不存在、仓库已空、重复调用都安全。
    """
    root = Path(root)
    if not root.exists():
        return
    repos = project_repos(root)
    keep = _protected_paths(root, repos)
    for repo in repos:
        try:
            _reset_repo(repo)
        except (OSError, subprocess.SubprocessError) as exc:
            # 坏仓库不带给后续用例：删掉让 init_repo 重建，并把原因打出来。
            print(f"[atoms-tests] 仓库重置失败，改为整仓删除：{repo}（{exc}）")
            remove_tree(repo)
    _prune(root, keep, set(repos))


def _session_pid(path: Path) -> int:
    suffix = path.name[len(_SESSION_PREFIX):]
    return int(suffix) if suffix.isdigit() else -1


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _make_writable(path: Path) -> None:
    """Windows 上 Git 对象是只读的：先递归解除只读位，否则 rmtree 会因 EACCES 半途失败。"""
    targets = [path]
    if path.is_dir():
        for current, dirs, files in os.walk(path):
            for name in dirs + files:
                targets.append(Path(current) / name)
    for target in targets:
        try:
            os.chmod(target, os.stat(target).st_mode | stat.S_IWRITE)
        except FileNotFoundError:
            continue


def _protected_paths(root: Path, repos: list[Path]) -> set[Path]:
    """需要保留的骨架：仓库自身及其祖先目录（到 root 为止）。"""
    keep = {root}
    for repo in repos:
        keep.add(repo)
        for parent in repo.parents:
            if parent == root:
                break
            keep.add(parent)
    return keep


def _prune(current: Path, keep: set[Path], repos: set[Path]) -> None:
    """删除 ``keep`` 之外的一切；仓库目录内部交给 git 重置，不再整目录删。"""
    if current in repos:
        return
    for child in list(current.iterdir()):
        if child in keep:
            _prune(child, keep, repos)
        else:
            remove_tree(child)


def _reset_repo(repo: Path) -> None:
    """把一个项目仓库清空到"刚 init 完"的状态：无 ref、无工作副本、无 index。

    保留 ``objects/``（可见历史只由 ref 决定，未引用对象不参与任何断言）与
    ``refs/`` ``logs/`` 的空目录（git 容忍；逐个目录删只会多留回收站记录）——
    ref 文件本身已由 ``update-ref -d`` 删除，连带删除各自的 reflog。
    """
    for ref in _git(repo, "for-each-ref", "--format=%(refname)").splitlines():
        ref = ref.strip()
        if ref:
            _git(repo, "update-ref", "-d", ref)
    git_dir = repo / ".git"
    # 先删 index：它仍登记着工作副本里的文件，留着会让 git clean 把这些文件当"已跟踪"而不删。
    for name in _REPO_METADATA:
        remove_tree(git_dir / name)
    _git(repo, "clean", "-xdff")
    # refs/ 目录本身必须存在，否则 git 认为这不是仓库（rev-parse 直接 128）。
    for name in ("heads", "tags"):
        (git_dir / "refs" / name).mkdir(parents=True, exist_ok=True)


def _git(repo: Path, *args: str) -> str:
    """执行单条 git 命令；非零退出抛错（调用方据此决定整仓删除）。"""
    env = os.environ.copy()
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    env.pop("GIT_INDEX_FILE", None)
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=_GIT_TIMEOUT_S,
        check=False,
    )
    if result.returncode != 0:
        raise subprocess.SubprocessError(
            f"git {' '.join(args)} 失败({result.returncode})：{(result.stderr or '').strip()[:200]}"
        )
    return result.stdout
