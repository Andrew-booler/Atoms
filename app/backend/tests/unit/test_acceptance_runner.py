"""验收-执行器-01/02：URL 白名单、子进程结果解析与超时映射。"""
import json
import subprocess

from schemas.acceptance import AcceptanceAssertion
from services import acceptance_runner


def _assertion() -> AcceptanceAssertion:
    return AcceptanceAssertion.model_validate(
        {
            "id": "tiles_initial",
            "source_quote": "棋子",
            "primitive": "initial_state",
            "target": ".tile",
            "expectation": {"checks": [{"kind": "count", "selector": ".tile", "equals": 2}]},
        }
    )


def test_local_url_whitelist():
    assert acceptance_runner.is_local_url("http://127.0.0.1:8080/")
    assert acceptance_runner.is_local_url("http://localhost:8080/")
    assert not acceptance_runner.is_local_url("http://example.com/")
    assert not acceptance_runner.is_local_url("http://user:pass@127.0.0.1:8080/")
    assert not acceptance_runner.is_local_url("file:///tmp/index.html")
    assert not acceptance_runner.is_local_url(None)


def test_runner_rejects_external_url_without_subprocess():
    outcome = acceptance_runner.PlaywrightRunner().run("http://example.com/", [_assertion()])
    assert outcome.status == "unavailable"
    assert outcome.reason == "preview_url_not_local"


def test_runner_parses_subprocess_results(monkeypatch):
    payload = {
        "status": "ok",
        "results": [
            {
                "assertion_id": "tiles_initial",
                "primitive": "initial_state",
                "origin": "new",
                "passed": True,
                "selector": ".tile",
                "expected": 2,
                "actual": 2,
                "duration_ms": 12,
            }
        ],
    }

    def fake_run(*_args, **_kwargs):
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(acceptance_runner.subprocess, "run", fake_run)
    outcome = acceptance_runner.PlaywrightRunner().run("http://127.0.0.1:9/", [_assertion()])
    assert outcome.status == "ok"
    assert outcome.results[0].passed is True
    assert outcome.results[0].assertion_id == "tiles_initial"


def test_runner_maps_total_timeout_to_failed(monkeypatch):
    def fake_run(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd=["python"], timeout=1)

    monkeypatch.setattr(acceptance_runner.subprocess, "run", fake_run)
    outcome = acceptance_runner.PlaywrightRunner().run("http://127.0.0.1:9/", [_assertion()])
    assert outcome.status == "failed"
    assert outcome.reason == "acceptance_timeout"


def test_runner_maps_browser_unavailable(monkeypatch):
    def fake_run(*_args, **_kwargs):
        return subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps({"status": "unavailable", "reason": "playwright_not_installed"}),
            stderr="",
        )

    monkeypatch.setattr(acceptance_runner.subprocess, "run", fake_run)
    outcome = acceptance_runner.PlaywrightRunner().run("http://127.0.0.1:9/", [_assertion()])
    assert outcome.status == "unavailable"
    assert outcome.reason == "playwright_not_installed"


def test_runner_never_passes_host_secrets_to_child(monkeypatch):
    monkeypatch.setenv("APP_AI_KEY", "secret-value")
    env = acceptance_runner._child_env()
    assert "APP_AI_KEY" not in env
