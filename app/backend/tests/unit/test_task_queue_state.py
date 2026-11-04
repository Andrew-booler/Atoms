"""Phase 12：队列状态机、排序与开关的纯函数测试（无数据库）。"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from core import error_codes
from core.exceptions import ConflictError
from services import task_queue as queue
from services import task_queue_state as state


def _entry(status: str) -> SimpleNamespace:
    return SimpleNamespace(
        status=status,
        started_at=None,
        finished_at=None,
        error_reason=None,
        error_message=None,
        result=None,
        updated_at=None,
    )


@pytest.mark.parametrize("current,target,allowed", list(state.iter_transition_matrix()))
def test_full_transition_matrix(current, target, allowed):
    assert state.can_transition(current, target) is allowed
    if not allowed:
        with pytest.raises(ConflictError) as excinfo:
            state.assert_transition(current, target)
        assert excinfo.value.code == error_codes.TASK_INVALID_TRANSITION
        assert excinfo.value.details == {"from": current, "to": target}


def test_unknown_status_is_never_allowed():
    assert state.can_transition("unknown", state.STATUS_RUNNING) is False


def test_apply_transition_stamps_started_at_only_for_running():
    entry = _entry(state.STATUS_QUEUED)
    moment = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)
    state.apply_transition(entry, state.STATUS_RUNNING, at=moment)

    assert entry.status == state.STATUS_RUNNING
    assert entry.started_at == moment
    assert entry.finished_at is None
    assert entry.updated_at == moment


def test_apply_transition_stamps_finished_at_and_reason_on_failure():
    entry = _entry(state.STATUS_RUNNING)
    moment = datetime(2026, 11, 5, 12, 5, tzinfo=timezone.utc)
    state.apply_transition(
        entry,
        state.STATUS_FAILED,
        at=moment,
        error_reason=state.RESTART_ERROR_REASON,
        error_message=state.RESTART_ERROR_MESSAGE,
    )

    assert entry.finished_at == moment
    assert entry.error_reason == "WORKER_RESTARTED"
    assert entry.error_message == state.RESTART_ERROR_MESSAGE


def test_terminal_statuses_cannot_transition_back_to_running():
    for terminal in state.TERMINAL_STATUSES:
        entry = _entry(terminal)
        with pytest.raises(ConflictError):
            state.apply_transition(entry, state.STATUS_RUNNING)


def test_reorder_ids_moves_forward_and_backward():
    assert state.reorder_ids([10, 11, 12, 13], 13, 1) == [10, 13, 11, 12]
    assert state.reorder_ids([10, 11, 12, 13], 10, 2) == [11, 12, 10, 13]


def test_reorder_ids_keeps_same_order_when_target_is_current_index():
    assert state.reorder_ids([10, 11, 12], 11, 1) == [10, 11, 12]


@pytest.mark.parametrize("target", [-1, 3, 99])
def test_reorder_ids_rejects_out_of_range_target(target):
    with pytest.raises(ValueError):
        state.reorder_ids([10, 11, 12], 10, target)


def test_reorder_ids_rejects_unknown_task():
    with pytest.raises(ValueError):
        state.reorder_ids([10, 11], 99, 0)


def test_queue_order_key_puts_running_then_queued_then_terminal():
    running = state.queue_order_key(state.STATUS_RUNNING, 5, 1)
    queued = state.queue_order_key(state.STATUS_QUEUED, 3, 2)
    succeeded = state.queue_order_key(state.STATUS_SUCCEEDED, 0, 3)

    assert running < queued < succeeded
    assert state.queue_order_key(state.STATUS_QUEUED, 1, 4) < state.queue_order_key(
        state.STATUS_QUEUED, 2, 5
    )


def test_queue_flag_defaults_to_disabled(monkeypatch):
    monkeypatch.delenv(queue.QUEUE_FLAG, raising=False)
    assert queue.is_task_queue_enabled() is False


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE"])
def test_queue_flag_accepts_truthy_values(monkeypatch, value):
    monkeypatch.setenv(queue.QUEUE_FLAG, value)
    assert queue.is_task_queue_enabled() is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "", "  "])
def test_queue_flag_rejects_falsy_values(monkeypatch, value):
    monkeypatch.setenv(queue.QUEUE_FLAG, value)
    assert queue.is_task_queue_enabled() is False


def test_user_concurrency_defaults_to_one(monkeypatch):
    monkeypatch.delenv(queue.USER_CONCURRENCY_ENV, raising=False)
    assert queue.user_concurrency_limit() == 1


@pytest.mark.parametrize("value,expected", [("2", 2), ("5", 5), ("0", 1), ("-3", 1)])
def test_user_concurrency_is_at_least_one(monkeypatch, value, expected):
    monkeypatch.setenv(queue.USER_CONCURRENCY_ENV, value)
    assert queue.user_concurrency_limit() == expected


def test_executing_task_context_defaults_to_none():
    assert queue.executing_task_id() is None


def test_serialize_task_parses_json_result():
    row = SimpleNamespace(
        id=7,
        project_id=3,
        kind="plan",
        status="succeeded",
        paused=False,
        position=0,
        enqueued_at=None,
        started_at=None,
        finished_at=None,
        error_reason=None,
        error_message=None,
        result='{"message_id": 11}',
        result_dict=lambda: {"message_id": 11},
    )
    assert queue.serialize_task(row)["result"] == {"message_id": 11}
