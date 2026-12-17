"""Playwright 验收执行器：父进程负责隔离、超时与结果解析。

浏览器运行在独立 Python 子进程中（``services.acceptance_browser``），主站
进程只等待结果；超时直接杀掉子进程，避免浏览器进程泄漏。执行器只允许
访问本机 ``127.0.0.1`` / ``localhost``，不访问公网。
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Protocol, Sequence
from urllib.parse import urlparse

from schemas.acceptance import AcceptanceAssertion, AcceptanceResult

BACKEND_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TOTAL_TIMEOUT_MS = 30_000
DEFAULT_ASSERTION_TIMEOUT_MS = 8_000
MAX_EVIDENCE_CHARS = 240

_ENV_ALLOWLIST = (
    "PATH",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "PLAYWRIGHT_BROWSERS_PATH",
    "PLAYWRIGHT_DOWNLOAD_HOST",
    "PYTHONPATH",
    "PYTHONHOME",
)


@dataclass
class RunnerOutcome:
    """执行器结论：ok 表示执行完成（结果可能含失败断言）。"""

    status: str
    results: List[AcceptanceResult] = field(default_factory=list)
    duration_ms: int = 0
    reason: Optional[str] = None
    runner: str = "playwright"


class AcceptanceRunner(Protocol):
    name: str

    def run(
        self,
        url: str,
        assertions: Sequence[AcceptanceAssertion],
        *,
        total_timeout_ms: int = DEFAULT_TOTAL_TIMEOUT_MS,
        assertion_timeout_ms: int = DEFAULT_ASSERTION_TIMEOUT_MS,
    ) -> RunnerOutcome: ...


def is_local_url(url: Optional[str]) -> bool:
    """只允许本机 http(s) 地址；拒绝凭据、公网域名与 file://。"""
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    return (parsed.hostname or "").lower() in {"127.0.0.1", "localhost", "::1"}


def _child_env() -> dict:
    """只传最小环境变量，避免把宿主密钥带进验收子进程。"""
    env = {key: os.environ[key] for key in _ENV_ALLOWLIST if key in os.environ}
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _evidence_text(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    return text[:MAX_EVIDENCE_CHARS]


def _parse_child_output(stdout: str) -> Optional[dict]:
    for line in reversed((stdout or "").strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _results_from_payload(payload: dict, assertions: Sequence[AcceptanceAssertion]) -> List[AcceptanceResult]:
    by_id = {item.id: item for item in assertions}
    results: List[AcceptanceResult] = []
    for raw in payload.get("results") or []:
        if not isinstance(raw, dict):
            continue
        assertion = by_id.get(str(raw.get("assertion_id") or ""))
        if assertion is None:
            continue
        results.append(
            AcceptanceResult(
                assertion_id=assertion.id,
                primitive=assertion.primitive,
                origin=assertion.origin,
                passed=bool(raw.get("passed")),
                not_applicable=bool(raw.get("not_applicable")),
                selector=str(raw.get("selector") or "")[:200] or None,
                expected=_evidence_text(raw.get("expected")) if raw.get("expected") is not None else None,
                actual=_evidence_text(raw.get("actual")) if raw.get("actual") is not None else None,
                duration_ms=int(raw.get("duration_ms") or 0),
                error=str(raw.get("error") or "")[:200] or None,
            )
        )
    return results


class PlaywrightRunner:
    """真实浏览器执行器；模块级单例由 ``get_runner`` 提供。"""

    name = "playwright"

    def run(
        self,
        url: str,
        assertions: Sequence[AcceptanceAssertion],
        *,
        total_timeout_ms: int = DEFAULT_TOTAL_TIMEOUT_MS,
        assertion_timeout_ms: int = DEFAULT_ASSERTION_TIMEOUT_MS,
    ) -> RunnerOutcome:
        started = time.monotonic()
        if not is_local_url(url):
            return RunnerOutcome(status="unavailable", reason="preview_url_not_local")
        payload = {
            "url": url,
            "assertions": [item.model_dump() for item in assertions],
            "total_timeout_ms": max(1000, int(total_timeout_ms)),
            "assertion_timeout_ms": max(500, int(assertion_timeout_ms)),
        }
        try:
            completed = subprocess.run(
                [sys.executable, "-m", "services.acceptance_browser"],
                input=json.dumps(payload, ensure_ascii=False),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=str(BACKEND_ROOT),
                env=_child_env(),
                timeout=max(3.0, total_timeout_ms / 1000 + 3.0),
            )
        except subprocess.TimeoutExpired:
            return RunnerOutcome(
                status="failed",
                duration_ms=int((time.monotonic() - started) * 1000),
                reason="acceptance_timeout",
            )
        except (OSError, ValueError):
            return RunnerOutcome(
                status="unavailable",
                duration_ms=int((time.monotonic() - started) * 1000),
                reason="runner_start_failed",
            )

        parsed = _parse_child_output(completed.stdout)
        duration_ms = int((time.monotonic() - started) * 1000)
        if parsed is None:
            return RunnerOutcome(status="unavailable", duration_ms=duration_ms, reason="runner_no_result")
        if parsed.get("status") == "unavailable":
            return RunnerOutcome(
                status="unavailable",
                duration_ms=duration_ms,
                reason=str(parsed.get("reason") or "browser_unavailable")[:120],
            )
        if parsed.get("status") != "ok":
            return RunnerOutcome(status="unavailable", duration_ms=duration_ms, reason="runner_bad_status")
        return RunnerOutcome(
            status="ok",
            results=_results_from_payload(parsed, assertions),
            duration_ms=duration_ms,
        )


_default_runner: AcceptanceRunner = PlaywrightRunner()


def get_runner() -> AcceptanceRunner:
    return _default_runner


def set_runner(runner: AcceptanceRunner) -> None:
    """测试注入 fake runner；生产不调用。"""
    global _default_runner
    _default_runner = runner


def reset_runner() -> None:
    global _default_runner
    _default_runner = PlaywrightRunner()


async def run_async(
    runner: AcceptanceRunner,
    url: str,
    assertions: Sequence[AcceptanceAssertion],
    *,
    total_timeout_ms: int = DEFAULT_TOTAL_TIMEOUT_MS,
    assertion_timeout_ms: int = DEFAULT_ASSERTION_TIMEOUT_MS,
) -> RunnerOutcome:
    """同步执行器放到线程池，避免阻塞事件循环与 SSE 轮询。"""
    return await asyncio.to_thread(
        runner.run,
        url,
        assertions,
        total_timeout_ms=total_timeout_ms,
        assertion_timeout_ms=assertion_timeout_ms,
    )
