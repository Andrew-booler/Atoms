"""验收-单元-04/06：门禁状态映射、报告持久化与回归集。"""
import json

import pytest

from core import error_codes
from schemas.acceptance import AcceptanceResult
from services import acceptance, acceptance_assertions
from services.acceptance_runner import RunnerOutcome


@pytest.fixture(autouse=True)
def _enable_acceptance(monkeypatch):
    """根 conftest 默认关闭验收；本文件默认开启，个别用例再显式关闭。"""
    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "enforce")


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

    def __init__(self, *, fail_ids=(), not_applicable_ids=()):
        self.fail_ids = set(fail_ids)
        self.not_applicable_ids = set(not_applicable_ids)

    def run(self, url, assertions, **_kwargs):
        return RunnerOutcome(
            status="ok",
            results=[
                AcceptanceResult(
                    assertion_id=item.id,
                    primitive=item.primitive,
                    origin=item.origin,
                    passed=item.id not in self.fail_ids and item.id not in self.not_applicable_ids,
                    not_applicable=item.id in self.not_applicable_ids,
                    selector=item.target or None,
                )
                for item in assertions
            ],
            duration_ms=1,
            runner="fake",
        )


class ParentReport:
    def __init__(self, assertions, content_sha256: str = "sha-parent"):
        self.status = "passed"
        self.content_sha256 = content_sha256
        self.assertions_json = json.dumps([item.model_dump() for item in assertions], ensure_ascii=False)


async def _evaluate(
    db, *, note="", preview="http://127.0.0.1:4321/", confirm=False, runner=None, manual_edit=False
):
    return await acceptance.evaluate(
        db,
        user_id="u1",
        project_id=101,
        iteration_id=9,
        version=Version(),
        base_version=ParentVersion(),
        requirement="做一个 2048 游戏",
        revision_note=note,
        preview_url=preview,
        confirm=confirm,
        runner=runner or FakeRunner(),
        manual_edit=manual_edit,
    )


async def test_missing_selector_is_not_applicable_and_unverified():
    db = FakeDb()
    outcome = await _evaluate(
        db, runner=FakeRunner(not_applicable_ids={"tiles_initial"})
    )
    assert outcome.status == acceptance.STATUS_UNVERIFIED
    assert outcome.allow is False
    assert outcome.reason == "assertions_not_applicable"
    assert any(item.not_applicable for item in outcome.results)


async def test_mode_off_skips_without_report(monkeypatch):
    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "off")
    db = FakeDb()
    outcome = await _evaluate(db)
    assert outcome.status == acceptance.STATUS_SKIPPED
    assert outcome.allow is True
    assert db.added == []


async def test_passed_assertions_allow_and_persist_report():
    db = FakeDb()
    outcome = await _evaluate(db)
    assert outcome.status == acceptance.STATUS_PASSED
    assert outcome.allow is True
    assert outcome.report_id is not None
    report = db.added[-1]
    assert report.status == "passed"
    assert report.user_id == "u1"
    assert report.project_id == 101
    assert report.iteration_id == 9
    assert report.version_id == 2
    assert report.content_sha256 == "sha-child"
    assert json.loads(report.assertions_json)
    assert "html" not in report.assertions_json.lower()
    assert acceptance.gate_error(outcome) is None


async def test_failed_assertion_blocks_with_acceptance_failed():
    db = FakeDb()
    outcome = await _evaluate(db, runner=FakeRunner(fail_ids={"tiles_initial"}))
    assert outcome.status == acceptance.STATUS_FAILED
    assert outcome.blocked is True
    error = acceptance.gate_error(outcome)
    assert error is not None
    assert error.http_status == 409
    assert error.code == error_codes.STUDIO_ACCEPTANCE_FAILED
    assert error.details["acceptance"]["failed"][0]["id"] == "tiles_initial"
    assert db.added[-1].status == "failed"


async def test_preview_unavailable_is_unverified_and_requires_confirmation():
    db = FakeDb()
    outcome = await _evaluate(db, preview=None)
    assert outcome.status == acceptance.STATUS_UNVERIFIED
    assert outcome.blocked is True
    error = acceptance.gate_error(outcome)
    assert error.code == error_codes.STUDIO_ACCEPTANCE_UNAVAILABLE
    assert db.added[-1].status == "unverified"

    confirmed = await _evaluate(FakeDb(), preview=None, confirm=True)
    assert confirmed.blocked is False
    assert confirmed.status == acceptance.STATUS_UNVERIFIED


async def test_not_applicable_requires_manual_confirmation():
    db = FakeDb()
    outcome = await _evaluate(db, note="把标题改成红色")
    assert outcome.status == acceptance.STATUS_NOT_APPLICABLE
    assert outcome.blocked is True
    error = acceptance.gate_error(outcome)
    assert error.code == error_codes.STUDIO_ACCEPTANCE_UNAVAILABLE
    assert error.details["confirmable"] is True
    assert "验收通过" not in outcome.summary

    confirmed = await _evaluate(FakeDb(), note="把标题改成红色", confirm=True)
    assert confirmed.status == acceptance.STATUS_NOT_APPLICABLE
    assert confirmed.blocked is False


async def test_parent_accepted_assertions_run_as_regression_and_block_on_failure():
    parent_assertions = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏", parent_version=ParentVersion()
    )
    db = FakeDb(parent_report=ParentReport(parent_assertions))
    outcome = await _evaluate(db, runner=FakeRunner(fail_ids={"tiles_initial"}))

    assert outcome.status == acceptance.STATUS_FAILED
    regression = [item for item in outcome.assertions if item.origin == "regression"]
    assert {item.id for item in regression} == {
        "tiles_initial",
        "score_initial",
        "tiles_move_within_board",
        "restart_resets",
    }
    assert any(item.assertion_id == "tiles_initial" and not item.passed for item in outcome.results)


async def test_parent_assertions_are_loaded_from_report():
    parent_assertions = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏", parent_version=ParentVersion()
    )
    loaded = await acceptance.load_parent_assertions(
        FakeDb(parent_report=ParentReport(parent_assertions)),
        user_id="u1",
        parent_version=ParentVersion(),
    )
    assert [item.id for item in loaded] == [item.id for item in parent_assertions]
    assert all(item.origin == "regression" for item in loaded)


async def test_parent_assertions_are_not_reused_when_content_sha_differs():
    """N1：报告指纹与父版本内容不一致时不再复用回归断言。"""
    parent_assertions = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏", parent_version=ParentVersion()
    )
    loaded = await acceptance.load_parent_assertions(
        FakeDb(
            parent_report=ParentReport(parent_assertions, content_sha256="sha-other")
        ),
        user_id="u1",
        parent_version=ParentVersion(),
    )
    assert loaded == []


async def test_manual_edit_regression_failure_is_downgraded_to_unverified():
    parent_assertions = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏", parent_version=ParentVersion()
    )
    db = FakeDb(parent_report=ParentReport(parent_assertions))
    outcome = await _evaluate(
        db, runner=FakeRunner(fail_ids={"tiles_initial"}), manual_edit=True
    )

    assert outcome.status == acceptance.STATUS_UNVERIFIED
    assert outcome.reason == acceptance.REASON_MANUAL_EDIT_REGRESSION
    assert outcome.blocked is True
    assert db.added[-1].status == "unverified"
    error = acceptance.gate_error(outcome)
    assert error.code == error_codes.STUDIO_ACCEPTANCE_UNAVAILABLE
    assert error.details["confirmable"] is True
    assert "降级为未验证" in outcome.summary

    confirmed = await _evaluate(
        FakeDb(parent_report=ParentReport(parent_assertions)),
        runner=FakeRunner(fail_ids={"tiles_initial"}),
        manual_edit=True,
        confirm=True,
    )
    assert confirmed.status == acceptance.STATUS_UNVERIFIED
    assert confirmed.blocked is False


async def test_manual_edit_new_assertion_failure_still_blocks():
    db = FakeDb()
    outcome = await _evaluate(
        db, runner=FakeRunner(fail_ids={"tiles_initial"}), manual_edit=True
    )

    assert outcome.status == acceptance.STATUS_FAILED
    assert outcome.blocked is True
    assert acceptance.gate_error(outcome).code == error_codes.STUDIO_ACCEPTANCE_FAILED
