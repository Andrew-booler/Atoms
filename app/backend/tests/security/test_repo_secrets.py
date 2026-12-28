"""Phase 7 仓库门禁：生产代码不得含硬编码凭据，.env 不得被提交，日志必须脱敏。

本文件随 ``pytest tests`` 自动收集；发现高危即失败，不依赖人工脚本。
"""
import shutil
import subprocess
from pathlib import Path

import pytest

from core.log_redaction import redact_sensitive_text
from services.security_scan import BLOCKING_SEVERITIES, scan_secrets

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parents[1]

#: 扫描器自身的规则定义包含示例模式，需排除以免自检误报。
_EXCLUDED_FILES = {"services/security_scan.py"}


def _production_sources():
    for path in BACKEND_ROOT.rglob("*.py"):
        relative = path.relative_to(BACKEND_ROOT).as_posix()
        if relative.startswith(("tests/", ".venv/", "alembic/")):
            continue
        if "__pycache__" in path.parts:
            continue
        if relative in _EXCLUDED_FILES:
            continue
        yield relative, path


def test_production_sources_have_no_blocking_secrets():
    findings = []
    for relative, path in _production_sources():
        report = scan_secrets(
            path.read_text(encoding="utf-8"), source=relative, ignore_comment_lines=True
        )
        for item in report["findings"]:
            if item["severity"] in BLOCKING_SEVERITIES:
                findings.append(f"{relative}:{item['line']} {item['rule']}")

    assert not findings, "生产代码发现疑似硬编码凭据：" + "；".join(findings)


def test_env_files_are_not_tracked():
    git = shutil.which("git")
    assert git, "安全门禁需要 git 才能验证 .env 是否被提交"

    result = subprocess.run(
        [git, "ls-files"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    offenders = [
        name
        for name in result.stdout.splitlines()
        if Path(name).name.startswith(".env") and not name.endswith(".env.example")
    ]
    assert not offenders, "以下 .env 文件被误提交：" + "、".join(offenders)

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in gitignore and ".env.local" in gitignore


def _git_lines(*args):
    """在仓库根执行 git 并返回非空输出行；git 不可用时直接失败。"""
    git = shutil.which("git")
    assert git, "仓库门禁需要 git 才能检查索引状态"
    result = subprocess.run(
        [git, *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _is_runtime_log_path(name):
    """运行期日志文件（*.log）或日志目录（任意层的 logs/）下的文件。"""
    parts = Path(name.replace("\\", "/")).parts
    return name.lower().endswith(".log") or any(part.lower() == "logs" for part in parts)


def test_runtime_logs_are_not_tracked():
    """日志一旦入库就会永久留在历史里，且可能带邮箱/用户 id，必须卡在索引层。"""
    offenders = [name for name in _git_lines("ls-files") if _is_runtime_log_path(name)]
    assert not offenders, "以下运行期日志被误提交：" + "、".join(offenders)


def test_untracked_runtime_logs_are_ignored():
    """未跟踪但未被忽略的日志，会被下一次 `git add -A` 带进仓库。"""
    offenders = [
        name
        for name in _git_lines("ls-files", "--others", "--exclude-standard")
        if _is_runtime_log_path(name)
    ]
    assert not offenders, "以下日志未被 .gitignore 覆盖：" + "、".join(offenders)


def test_gitignore_covers_runtime_logs():
    rules = {
        line.strip()
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    }
    assert "*.log" in rules, ".gitignore 必须忽略 *.log"
    assert "logs/" in rules, ".gitignore 必须忽略任意层的 logs/ 目录"


def test_log_redaction_removes_sensitive_values():
    raw = (
        "api_key=sk-live-abcdefghijklmnop "
        "password='SuperSecret123' "
        "postgresql://user:dbpass@db.example.com/app "
        "Authorization: Bearer abcdefghijklmnop123"
    )
    redacted = redact_sensitive_text(raw)
    for secret in ("sk-live-abcdefghijklmnop", "SuperSecret123", "dbpass", "abcdefghijklmnop123"):
        assert secret not in redacted, f"日志未脱敏：{secret}"

    assert scan_secrets(raw)["blocked"] is True


@pytest.mark.parametrize(
    "line",
    [
        "-----BEGIN OPENSSH PRIVATE KEY-----",
        "token = 'ghp_" + "a" * 30 + "'",
        "assigned_access_key = 'AKIA" + "A" * 16 + "'",
    ],
)
def test_known_secret_shapes_are_blocking(line):
    report = scan_secrets(line)
    assert report["blocked"] is True
    assert report["findings"]
