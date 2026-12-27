"""验收第二批单元：证据回注文本、重试上限、重试审计与删除断言确认。"""
import json

import pytest

from schemas.acceptance import AcceptanceResult
from services import acceptance, acceptance_assertions
from services.acceptance_runner import RunnerOutcome


@pytest.fixture(autouse=True)
def _enable_acceptance(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "enforce")
    monkeypatch.setenv("STUDIO_ACCEPTANCE_RETRY_LIMIT", "1")


class FakeDb:
    def __init__(self, parent_report=None):
        self.added = []
        self.parent_report = parent_report

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        for index, obj in enumerate(self.added, start=1):
            if getattr(obj, "id", None) is None:
                obj.id = index

    async def scalar(self, _stmt):
        return self.parent_report


class Version:
    def __init__(self, version_id: int = 2):
        self.id = version_id
        self.acceptance_status = None
        self.content_sha256 = "sha-child"


class ParentVersion:
    def __init__(self):
        self.id = 1
        self.content_sha256 = "sha-parent"
        self.feature_snapshot = json.dumps(
            {
                "version": 1,
                "source": "outline.features",
                "features": [
                    {"key": "board", "label": "4×4 棋盘", "source": "explicit"},
                    {"key": "score", "label": "分数与最高分", "source": "explicit"},
                    {"key": "tiles", "label": "棋子生成动画", "source": "explicit"},
                    {"key": "restart", "label": "重新开始按钮", "source": "explicit"},
                    {"key": "move", "label": "方向键移动并合成", "source": "interaction"},
                ],
            },
            ensure_ascii=False,
        )
        self.outline_json = None


class FakeRunner:
    name = "fake"

    def __init__(self, *, fail_ids=()):
        self.fail_ids = set(fail_ids)

    def run(self, url, assertions, **_kwargs):
        return RunnerOutcome(
            status="ok",
            results=[
                AcceptanceResult(
                    assertion_id=item.id,
                    primitive=item.primitive,
                    origin=item.origin,
                    passed=item.id not in self.fail_ids,
                    selector=item.target or None,
                )
                for item in assertions
            ],
            duration_ms=1,
            runner="fake",
        )


class ParentReport:
    def __init__(self, assertions):
        self.status = "passed"
        self.content_sha256 = "sha-parent"
        self.assertions_json = json.dumps(
            [item.model_dump() for item in assertions], ensure_ascii=False
        )


async def _evaluate(db, *, runner=None, **overrides):
    params = {
        "user_id": "u1",
        "project_id": 101,
        "iteration_id": 9,
        "version": Version(),
        "base_version": ParentVersion(),
        "requirement": "做一个 2048 游戏",
        "revision_note": "",
        "preview_url": "http://127.0.0.1:4321/",
        "confirm": False,
        "runner": runner or FakeRunner(),
    }
    params.update(overrides)
    return await acceptance.evaluate(db, **params)


def test_retry_evidence_text_keeps_minimal_evidence_only():
    results = [
        AcceptanceResult(assertion_id="passed_one", primitive="count", passed=True),
        AcceptanceResult(
            assertion_id="score_expected",
            primitive="text_value",
            passed=False,
            selector="#score",
            expected="100",
            actual="0",
            error="number_mismatch",
        ),
    ]
    text = acceptance.retry_evidence_text(results)

    assert "score_expected" in text
    assert "#score" in text
    assert "100" in text and "0" in text
    assert "number_mismatch" in text
    assert "passed_one" not in text
    assert "<html" not in text.lower()
    assert "截图" not in text


def test_with_evidence_keeps_original_requirement():
    text = acceptance.with_evidence("把分数显示改成 100 分", "- [score] 期望 100")
    assert text.startswith("把分数显示改成 100 分")
    assert "- [score] 期望 100" in text
    assert acceptance.with_evidence("原需求", "") == "原需求"


def test_retry_limit_is_configurable_but_capped(monkeypatch):
    monkeypatch.delenv("STUDIO_ACCEPTANCE_RETRY_LIMIT", raising=False)
    assert acceptance.retry_limit() == 1
    monkeypatch.setenv("STUDIO_ACCEPTANCE_RETRY_LIMIT", "0")
    assert acceptance.retry_limit() == 0
    monkeypatch.setenv("STUDIO_ACCEPTANCE_RETRY_LIMIT", "9")
    assert acceptance.retry_limit() == 1


async def test_retry_attempt_and_origin_are_persisted_in_report():
    db = FakeDb()
    outcome = await _evaluate(db, attempt=2, retry_of_report_id=7)

    assert outcome.attempts == 2
    report = db.added[-1]
    assert report.attempt == 2
    assert report.retry_of_report_id == 7
    assert json.loads(report.deleted_assertions_json) == []


async def test_model_completion_used_when_rules_yield_nothing():
    raw = [
        {
            "id": "counter_text",
            "source_quote": "点击按钮后计数加一",
            "primitive": "text_value",
            "target": "#count",
            "expectation": {"checks": [{"kind": "number", "selector": "#count", "equals": 1}]},
        }
    ]
    db = FakeDb()

    async def completer():
        return raw

    outcome = await _evaluate(
        db,
        requirement="点击按钮后计数加一",
        base_version=None,
        assertion_completer=completer,
    )

    assert outcome.status == acceptance.STATUS_PASSED
    assert [item.id for item in outcome.assertions] == ["counter_text"]
    assert outcome.assertions[0].source_quote == "点击按钮后计数加一"


async def test_model_completion_failure_falls_back_to_rules():
    db = FakeDb()

    async def broken():
        raise RuntimeError("provider down")

    outcome = await _evaluate(
        db,
        requirement="点击按钮后计数加一",
        base_version=None,
        assertion_completer=broken,
    )
    assert outcome.status == acceptance.STATUS_NOT_APPLICABLE
    assert outcome.blocked is True
    assert outcome.reason == "not_applicable"

    over_limit = FakeDb()

    async def too_many():
        return [
            {
                "id": f"m{index}",
                "source_quote": "点击按钮后计数加一",
                "primitive": "text_value",
                "target": "#count",
                "expectation": {
                    "checks": [{"kind": "number", "selector": "#count", "equals": index}]
                },
            }
            for index in range(6)
        ]

    capped = await _evaluate(
        over_limit,
        requirement="点击按钮后计数加一",
        base_version=None,
        assertion_completer=too_many,
    )
    assert capped.status == acceptance.STATUS_NOT_APPLICABLE
    assert capped.assertions == []


async def test_removing_regression_assertion_requires_explicit_confirmation():
    parent_assertions = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏", parent_version=ParentVersion()
    )
    db = FakeDb(parent_report=ParentReport(parent_assertions))
    outcome = await _evaluate(db, remove_assertion_ids=["tiles_initial"])

    assert outcome.status == acceptance.STATUS_UNVERIFIED
    assert outcome.blocked is True
    assert outcome.reason == acceptance.REASON_ASSERTION_REMOVAL
    assert [item["id"] for item in outcome.deleted_assertions] == ["tiles_initial"]
    error = acceptance.gate_error(outcome)
    assert error is not None
    assert error.details["confirmable"] is True
    assert error.details["acceptance"]["deleted"][0]["id"] == "tiles_initial"
    report = db.added[-1]
    assert json.loads(report.deleted_assertions_json)[0]["id"] == "tiles_initial"
    assert report.status == "unverified"

    confirmed_db = FakeDb(parent_report=ParentReport(parent_assertions))
    confirmed = await _evaluate(
        confirmed_db,
        remove_assertion_ids=["tiles_initial"],
        confirm_assertion_removal=True,
    )
    assert confirmed.status == acceptance.STATUS_PASSED
    assert "tiles_initial" not in {item.id for item in confirmed.assertions}
    deleted = json.loads(confirmed_db.added[-1].deleted_assertions_json)
    assert [item["id"] for item in deleted] == ["tiles_initial"]
