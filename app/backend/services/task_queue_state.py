"""Phase 12：队列状态机与排序的纯函数。

状态转换：
    queued → running → succeeded | failed
    queued → cancelled
    succeeded / failed / cancelled 为终态，不可再转换。

暂停不是状态：``paused`` 只是 queued 项上的布尔标记，暂停/恢复不改变 status，
因此恢复后仍沿用原 position，保持相对顺序。

本模块不碰数据库，便于对全部 5×5 转换矩阵做确定性单测。
"""
from datetime import datetime
from typing import Any, Iterable, List, Optional, Sequence

from core import error_codes
from core.exceptions import ConflictError

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

ALL_STATUSES: tuple[str, ...] = (
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCEEDED,
    STATUS_FAILED,
    STATUS_CANCELLED,
)
TERMINAL_STATUSES: frozenset[str] = frozenset(
    {STATUS_SUCCEEDED, STATUS_FAILED, STATUS_CANCELLED}
)

#: 唯一合法的转换集合；不在表中的组合一律视为非法转换。
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    STATUS_QUEUED: frozenset({STATUS_RUNNING, STATUS_CANCELLED}),
    STATUS_RUNNING: frozenset({STATUS_SUCCEEDED, STATUS_FAILED}),
    STATUS_SUCCEEDED: frozenset(),
    STATUS_FAILED: frozenset(),
    STATUS_CANCELLED: frozenset(),
}

#: 进程重启语义：running 无断点续跑能力，启动时统一标记为失败。
RESTART_ERROR_REASON = "WORKER_RESTARTED"
RESTART_ERROR_MESSAGE = "服务重启，执行中的任务已标记失败；排队中的任务会继续执行。"


def can_transition(current: str, target: str) -> bool:
    """当前状态能否转换到目标状态；未知状态一律不允许。"""
    return target in ALLOWED_TRANSITIONS.get(current, frozenset())


def assert_transition(current: str, target: str) -> None:
    """非法转换抛出 409，details 保留 from/to 便于审计与断言。"""
    if not can_transition(current, target):
        raise ConflictError(
            error_codes.TASK_INVALID_TRANSITION,
            details={"from": current, "to": target},
        )


def apply_transition(
    entry: Any,
    target: str,
    *,
    at: Optional[datetime] = None,
    error_reason: Optional[str] = None,
    error_message: Optional[str] = None,
    result: Optional[dict[str, Any]] = None,
) -> Any:
    """在内存对象上执行一次受守卫的状态转换并写入时间戳。

    ``at`` 由调用方注入（测试可传固定时间），默认取当前时间。
    """
    current = entry.status
    assert_transition(current, target)
    moment = at or datetime.now().astimezone()
    entry.status = target
    entry.updated_at = moment
    if target == STATUS_RUNNING:
        entry.started_at = moment
    if target in TERMINAL_STATUSES:
        entry.finished_at = moment
    if error_reason is not None:
        entry.error_reason = error_reason
    if error_message is not None:
        entry.error_message = error_message
    if result is not None:
        entry.result = result
    return entry


def reorder_ids(ordered_ids: Sequence[int], task_id: int, target: int) -> List[int]:
    """把 task_id 移动到 target 下标（0 起），返回新的有序 id 列表。

    target 越界、任务不在列表中时抛 ValueError，由服务层转换为 422。
    """
    ids = list(ordered_ids)
    if task_id not in ids:
        raise ValueError("任务不在待重排列表中。")
    if target < 0 or target >= len(ids):
        raise ValueError("目标位置超出队列范围。")
    ids.remove(task_id)
    ids.insert(target, task_id)
    return ids


def queue_order_key(status: str, position: int, task_id: int) -> tuple:
    """列表展示排序：running → queued（按 position）→ 终态（新的在前）。"""
    if status == STATUS_RUNNING:
        return (0, 0, task_id)
    if status == STATUS_QUEUED:
        return (1, position, task_id)
    return (2, 0, -task_id)


def iter_transition_matrix() -> Iterable[tuple[str, str, bool]]:
    """枚举全部 5×5 转换组合，供测试逐条断言。"""
    for current in ALL_STATUSES:
        for target in ALL_STATUSES:
            yield current, target, can_transition(current, target)
