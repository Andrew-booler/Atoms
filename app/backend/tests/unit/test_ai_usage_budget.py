import pytest

from services import ai_usage
from services.studio_validation_run import ValidationRun


def test_budget_blocks_next_call_before_request():
    ai_usage.start_budget(100)
    try:
        ai_usage.record_usage({"prompt_tokens": 60, "completion_tokens": 20})
        with pytest.raises(ai_usage.BudgetExceededError):
            ai_usage.ensure_budget(
                stage="artifact", max_completion_tokens=100, prompt_chars=90
            )
        assert ai_usage.budget_snapshot()["remaining"] == 20
    finally:
        ai_usage.reset_budget()


def test_budget_rejects_first_call_when_reservation_exceeds_limit():
    ai_usage.start_budget(50)
    try:
        with pytest.raises(ai_usage.BudgetExceededError):
            ai_usage.ensure_budget(
                stage="plan", max_completion_tokens=80, prompt_chars=30
            )
    finally:
        ai_usage.reset_budget()


@pytest.mark.asyncio
async def test_validation_run_creates_one_project_and_one_call_per_stage():
    run = ValidationRun(budget_tokens=1_000)
    project_calls = 0
    stage_calls = 0

    async def create_project():
        nonlocal project_calls
        project_calls += 1
        return 42

    async def create_artifact():
        nonlocal stage_calls
        stage_calls += 1
        return "html"

    try:
        first = await run.ensure_project(create_project)
        second = await run.ensure_project(create_project)
        one = await run.run_stage("artifact", create_artifact)
        two = await run.run_stage("artifact", create_artifact)
    finally:
        run.close()

    assert first == second == 42
    assert project_calls == 1
    assert stage_calls == 1
    assert one == two == "html"
