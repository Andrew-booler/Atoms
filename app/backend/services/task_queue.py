"""Phase 12：进程内任务队列（数据库持久化，单实例）。

设计取舍：不引入 Redis/Celery/RQ/RabbitMQ，避免在内存紧张的开发机上再起中间件；
队列状态全部落在 ``task_queue_items``，调度循环与请求处理都在同一进程内。

并发约束（单实例语义）：
- 同一项目同一时刻最多 1 个 running；
- 同一用户同一时刻最多 ``APP_TASK_QUEUE_USER_CONCURRENCY``（默认 1）个 running。

开关 ``APP_TASK_QUEUE_ENABLED`` 默认关闭；关闭时生成接口完全不进入本模块，
参数形状与同步执行路径保持逐字一致。

重启语义：进程启动时把残留的 running 统一转为 failed（原因 WORKER_RESTARTED），
queued 保留并按原 position 继续执行；**不提供断点续跑**。
"""
import asyncio
import contextvars
import json
import logging
import os
import weakref
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core import error_codes
from core.environment import get_env_int
from core.exceptions import AppError, ConflictError, NotFoundError, ValidationError
from models.task_queue import TaskQueueItem
from services import task_queue_state as state

logger = logging.getLogger(__name__)

QUEUE_FLAG = "APP_TASK_QUEUE_ENABLED"
USER_CONCURRENCY_ENV = "APP_TASK_QUEUE_USER_CONCURRENCY"
POLL_SECONDS_ENV = "APP_TASK_QUEUE_POLL_SECONDS"

#: 任务参数与结果的上限，避免把大段 HTML 写进队列表。
MAX_PAYLOAD_CHARS = 20000
MAX_RESULT_CHARS = 4000

#: 执行器签名：``(session, user_id=..., project_id=..., payload=...) -> dict``。
TaskExecutor = Callable[..., Awaitable[Dict[str, Any]]]
_EXECUTORS: Dict[str, TaskExecutor] = {}

_EXECUTING_TASK: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "task_queue_executing", default=None
)

#: 每个事件循环一把调度锁，串行化「检查并发 → 占用/入队」的判定。
_SCHEDULING_LOCKS: "weakref.WeakKeyDictionary[Any, asyncio.Lock]" = weakref.WeakKeyDictionary()


def is_task_queue_enabled() -> bool:
    """是否启用任务队列（默认关闭）。"""
    raw = (os.environ.get(QUEUE_FLAG) or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def user_concurrency_limit() -> int:
    """单用户并发上限，最小 1；非法值回落到默认 1。"""
    return max(1, get_env_int(USER_CONCURRENCY_ENV, default=1))


def executing_task_id() -> Optional[int]:
    """当前是否由队列 worker 正在执行任务；生成接口据此跳过再次入队。"""
    return _EXECUTING_TASK.get()


def register_executor(kind: str, executor: TaskExecutor) -> None:
    _EXECUTORS[kind] = executor


def _scheduling_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _SCHEDULING_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _SCHEDULING_LOCKS[loop] = lock
    return lock


def _now() -> datetime:
    return datetime.now().astimezone()


def _dump(data: Optional[Dict[str, Any]], limit: int, *, strict: bool) -> str:
    """序列化为 JSON；payload 超限直接拒绝，result 超限截断保留可观测性。"""
    raw = json.dumps(data or {}, ensure_ascii=False, default=str)
    if len(raw) <= limit:
        return raw
    if strict:
        raise ValidationError(
            error_codes.INTERNAL_VALIDATION_FAILED,
            details={"reason": "payload 超出队列存储上限", "limit": limit},
        )
    return json.dumps(
        {"truncated": True, "limit": limit}, ensure_ascii=False
    )


def serialize_task(row: TaskQueueItem) -> Dict[str, Any]:
    return {
        "id": row.id,
        "project_id": row.project_id,
        "kind": row.kind,
        "status": row.status,
        "paused": bool(row.paused),
        "position": row.position,
        "enqueued_at": row.enqueued_at,
        "started_at": row.started_at,
        "finished_at": row.finished_at,
        "error_reason": row.error_reason,
        "error_message": row.error_message,
        "result": row.result_dict(),
    }


async def _next_position(db: AsyncSession, *, user_id: str, project_id: int) -> int:
    current = await db.scalar(
        select(func.max(TaskQueueItem.position)).where(
            TaskQueueItem.user_id == user_id,
            TaskQueueItem.project_id == project_id,
            TaskQueueItem.status == state.STATUS_QUEUED,
        )
    )
    return 0 if current is None else int(current) + 1


async def _running_count(
    db: AsyncSession, *, user_id: str, project_id: Optional[int] = None
) -> int:
    conditions = [
        TaskQueueItem.user_id == user_id,
        TaskQueueItem.status == state.STATUS_RUNNING,
    ]
    if project_id is not None:
        conditions.append(TaskQueueItem.project_id == project_id)
    return int(await db.scalar(select(func.count(TaskQueueItem.id)).where(*conditions)) or 0)


async def _has_unpaused_queued(db: AsyncSession, *, user_id: str, project_id: int) -> bool:
    found = await db.scalar(
        select(TaskQueueItem.id)
        .where(
            TaskQueueItem.user_id == user_id,
            TaskQueueItem.project_id == project_id,
            TaskQueueItem.status == state.STATUS_QUEUED,
            TaskQueueItem.paused.is_(False),
        )
        .limit(1)
    )
    return found is not None


async def _create_row(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    kind: str,
    payload: Dict[str, Any],
) -> TaskQueueItem:
    row = TaskQueueItem(
        user_id=user_id,
        project_id=project_id,
        kind=kind,
        status=state.STATUS_QUEUED,
        paused=False,
        position=0,
        payload=_dump(payload, MAX_PAYLOAD_CHARS, strict=True),
        result="{}",
        enqueued_at=_now(),
    )
    db.add(row)
    await db.flush()
    return row


async def enqueue(
    db: AsyncSession, *, user_id: str, project_id: int, kind: str, payload: Dict[str, Any]
) -> TaskQueueItem:
    """仅入队（手动提交的后续指令），由 worker 按顺序执行。"""
    async with _scheduling_lock():
        # 先算位置再插入：插入后 autoflush 会让 max(position) 把新行算进去。
        position = await _next_position(db, user_id=user_id, project_id=project_id)
        row = await _create_row(
            db, user_id=user_id, project_id=project_id, kind=kind, payload=payload
        )
        row.position = position
        await db.commit()
        await db.refresh(row)
    return row


async def admit_or_enqueue(
    db: AsyncSession, *, user_id: str, project_id: int, kind: str, payload: Dict[str, Any]
) -> Tuple[TaskQueueItem, bool]:
    """请求到达时的调度判定。

    返回 ``(task, started)``：
    - started=True：当前项目空闲、用户并发未满且前面没有未暂停的排队项，
      任务被记为 running，由本次请求同步执行；
    - started=False：任务进入 queued，调用方应返回 202 并等待 worker。
    """
    async with _scheduling_lock():
        if await _running_count(db, user_id=user_id, project_id=project_id) == 0:
            if await _running_count(db, user_id=user_id) < user_concurrency_limit():
                if not await _has_unpaused_queued(db, user_id=user_id, project_id=project_id):
                    row = await _create_row(
                        db, user_id=user_id, project_id=project_id, kind=kind, payload=payload
                    )
                    state.apply_transition(row, state.STATUS_RUNNING, at=_now())
                    await db.commit()
                    await db.refresh(row)
                    return row, True
        position = await _next_position(db, user_id=user_id, project_id=project_id)
        row = await _create_row(
            db, user_id=user_id, project_id=project_id, kind=kind, payload=payload
        )
        row.position = position
        await db.commit()
        await db.refresh(row)
        return row, False


async def list_tasks(
    db: AsyncSession, *, user_id: str, project_id: int
) -> List[TaskQueueItem]:
    rows = (
        await db.execute(
            select(TaskQueueItem)
            .where(
                TaskQueueItem.user_id == user_id,
                TaskQueueItem.project_id == project_id,
            )
            .order_by(TaskQueueItem.position.asc(), TaskQueueItem.id.asc())
        )
    ).scalars().all()
    return sorted(
        rows,
        key=lambda row: state.queue_order_key(row.status, row.position, row.id),
    )


async def delete_project_tasks(
    db: AsyncSession, *, user_id: str, project_id: int
) -> None:
    """删除项目时同步清理队列记录（调用方负责提交事务）。"""
    await db.execute(
        delete(TaskQueueItem).where(
            TaskQueueItem.user_id == user_id,
            TaskQueueItem.project_id == project_id,
        )
    )


async def get_task(
    db: AsyncSession, *, user_id: str, project_id: int, task_id: int
) -> TaskQueueItem:
    row = (
        await db.execute(
            select(TaskQueueItem).where(
                TaskQueueItem.id == task_id,
                TaskQueueItem.user_id == user_id,
                TaskQueueItem.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    return row


async def reorder(db: AsyncSession, task: TaskQueueItem, target: int) -> TaskQueueItem:
    """仅 queued 可重排；按目标下标重写同项目 queued 的 position。"""
    async with _scheduling_lock():
        if task.status != state.STATUS_QUEUED:
            raise ConflictError(
                error_codes.TASK_NOT_REORDERABLE, details={"status": task.status}
            )
        siblings = (
            await db.execute(
                select(TaskQueueItem)
                .where(
                    TaskQueueItem.user_id == task.user_id,
                    TaskQueueItem.project_id == task.project_id,
                    TaskQueueItem.status == state.STATUS_QUEUED,
                )
                .order_by(TaskQueueItem.position.asc(), TaskQueueItem.id.asc())
            )
        ).scalars().all()
        try:
            ordered = state.reorder_ids([row.id for row in siblings], task.id, target)
        except ValueError as exc:
            raise ValidationError(
                error_codes.INTERNAL_VALIDATION_FAILED, details={"reason": str(exc)}
            ) from exc
        by_id = {row.id: row for row in siblings}
        for index, task_id in enumerate(ordered):
            by_id[task_id].position = index
            by_id[task_id].updated_at = _now()
        await db.commit()
        await db.refresh(task)
    return task


async def pause(db: AsyncSession, task: TaskQueueItem) -> TaskQueueItem:
    """只暂停尚未开始的 queued 项；running 返回 409 并说明原因。"""
    if task.status == state.STATUS_RUNNING:
        raise ConflictError(
            error_codes.TASK_NOT_PAUSABLE,
            details={"status": task.status, "reason": "任务已开始执行，无法暂停。"},
        )
    if task.status != state.STATUS_QUEUED:
        raise ConflictError(
            error_codes.TASK_NOT_PAUSABLE, details={"status": task.status}
        )
    if not task.paused:
        task.paused = True
        task.updated_at = _now()
        await db.commit()
        await db.refresh(task)
    return task


async def resume(db: AsyncSession, task: TaskQueueItem) -> TaskQueueItem:
    """恢复被暂停的 queued 项；position 不变，因此保持原相对顺序。"""
    if task.status == state.STATUS_RUNNING:
        raise ConflictError(
            error_codes.TASK_NOT_RESUMABLE,
            details={"status": task.status, "reason": "任务已开始执行，无需恢复。"},
        )
    if task.status != state.STATUS_QUEUED:
        raise ConflictError(
            error_codes.TASK_NOT_RESUMABLE, details={"status": task.status}
        )
    if task.paused:
        task.paused = False
        task.updated_at = _now()
        await db.commit()
        await db.refresh(task)
    return task


async def cancel(db: AsyncSession, task: TaskQueueItem) -> TaskQueueItem:
    """取消尚未开始的 queued 项。running 不支持取消（无协作式中断）。"""
    if task.status != state.STATUS_QUEUED:
        reason = (
            "任务已开始执行，当前版本不支持取消执行中的任务。"
            if task.status == state.STATUS_RUNNING
            else "任务已结束，无法取消。"
        )
        raise ConflictError(
            error_codes.TASK_NOT_CANCELLABLE,
            details={"status": task.status, "reason": reason},
        )
    state.apply_transition(task, state.STATUS_CANCELLED, at=_now())
    await db.commit()
    await db.refresh(task)
    return task


async def recover_after_restart(db: AsyncSession) -> int:
    """启动时清理残留 running：标记 failed（WORKER_RESTARTED），queued 原样保留。"""
    rows = (
        await db.execute(
            select(TaskQueueItem).where(TaskQueueItem.status == state.STATUS_RUNNING)
        )
    ).scalars().all()
    moment = _now()
    for row in rows:
        state.apply_transition(
            row,
            state.STATUS_FAILED,
            at=moment,
            error_reason=state.RESTART_ERROR_REASON,
            error_message=state.RESTART_ERROR_MESSAGE,
        )
    if rows:
        await db.commit()
        logger.warning("任务队列重启恢复：%d 个 running 任务已标记为 failed", len(rows))
    return len(rows)


async def claim_next(db: AsyncSession) -> Optional[TaskQueueItem]:
    """领取下一个可执行的 queued 任务（跳过 paused），受项目/用户并发约束。"""
    async with _scheduling_lock():
        candidates = (
            await db.execute(
                select(TaskQueueItem)
                .where(
                    TaskQueueItem.status == state.STATUS_QUEUED,
                    TaskQueueItem.paused.is_(False),
                )
                .order_by(TaskQueueItem.position.asc(), TaskQueueItem.id.asc())
            )
        ).scalars().all()
        project_counts: Dict[Tuple[str, int], int] = {}
        user_counts: Dict[str, int] = {}
        for row in candidates:
            key = (row.user_id, row.project_id)
            if key not in project_counts:
                project_counts[key] = await _running_count(
                    db, user_id=row.user_id, project_id=row.project_id
                )
            if project_counts[key] > 0:
                continue
            if row.user_id not in user_counts:
                user_counts[row.user_id] = await _running_count(db, user_id=row.user_id)
            if user_counts[row.user_id] >= user_concurrency_limit():
                continue
            state.apply_transition(row, state.STATUS_RUNNING, at=_now())
            await db.commit()
            await db.refresh(row)
            return row
    return None


async def _safe_rollback(db: AsyncSession) -> None:
    rollback = getattr(db, "rollback", None)
    if rollback is None:
        return
    try:
        await rollback()
    except Exception:  # noqa: BLE001 - 回滚失败不应掩盖原始错误
        logger.warning("任务队列回滚失败", exc_info=True)


async def _finish(
    db: AsyncSession,
    task: TaskQueueItem,
    target: str,
    *,
    result: Optional[Dict[str, Any]] = None,
    error_reason: Optional[str] = None,
    error_message: Optional[str] = None,
) -> None:
    try:
        state.apply_transition(
            task,
            target,
            at=_now(),
            result=_dump(result, MAX_RESULT_CHARS, strict=False) if result is not None else None,
            error_reason=error_reason,
            error_message=error_message,
        )
        await db.commit()
    except Exception:  # noqa: BLE001 - 收尾失败只记日志，不改变对外结果
        logger.warning("更新任务状态失败：task=%s target=%s", getattr(task, "id", None), target, exc_info=True)
        await _safe_rollback(db)


def _failure_details(exc: Exception) -> Tuple[str, str]:
    if isinstance(exc, AppError):
        return exc.code, exc.message
    return error_codes.INTERNAL_ERROR, type(exc).__name__


async def _mark_inline(
    db: AsyncSession,
    task_id: int,
    *,
    succeeded: Optional[Dict[str, Any]] = None,
    exc: Optional[Exception] = None,
) -> None:
    """同步执行的请求收尾；任何异常只记日志，不改变对外的生成响应。"""
    try:
        if exc is not None:
            # 丢弃失败路径上尚未提交的改动，避免把中间状态一起写库。
            await _safe_rollback(db)
        task = (
            await db.execute(select(TaskQueueItem).where(TaskQueueItem.id == task_id))
        ).scalar_one_or_none()
        if task is None:
            return
        await finish_task(db, task, succeeded=succeeded, exc=exc)
    except Exception:  # noqa: BLE001 - 队列记录失败不得阻断生成
        logger.warning("同步任务收尾失败：task=%s", task_id, exc_info=True)
        await _safe_rollback(db)


async def mark_inline_succeeded(
    db: AsyncSession, task_id: int, result: Optional[Dict[str, Any]] = None
) -> None:
    await _mark_inline(db, task_id, succeeded=result or {})


async def mark_inline_failed(db: AsyncSession, task_id: int, exc: Exception) -> None:
    await _mark_inline(db, task_id, exc=exc)


async def finish_task(
    db: AsyncSession,
    task: TaskQueueItem,
    *,
    succeeded: Optional[Dict[str, Any]] = None,
    exc: Optional[Exception] = None,
) -> None:
    """统一收尾入口：成功写 result，失败写 DOMAIN_REASON 与脱敏 message。"""
    if exc is not None:
        reason, message = _failure_details(exc)
        await _finish(
            db, task, state.STATUS_FAILED, error_reason=reason, error_message=message
        )
    else:
        await _finish(db, task, state.STATUS_SUCCEEDED, result=succeeded or {})


async def _reload_task(db: AsyncSession, task_id: int) -> Optional[TaskQueueItem]:
    """重新读取任务行。

    rollback/commit 可能让原对象过期，直接读属性会在异步会话里触发懒加载错误，
    所有收尾路径都通过重新 select 拿到新对象。
    """
    return (
        await db.execute(select(TaskQueueItem).where(TaskQueueItem.id == task_id))
    ).scalar_one_or_none()


async def execute_claimed(
    db: AsyncSession, task: TaskQueueItem, executors: Optional[Dict[str, TaskExecutor]] = None
) -> None:
    registry = _EXECUTORS if executors is None else executors
    executor = registry.get(task.kind)
    task_id = task.id
    if executor is None:
        await finish_task(
            db,
            task,
            exc=ConflictError(
                error_codes.TASK_EXECUTOR_UNAVAILABLE, details={"kind": task.kind}
            ),
        )
        return
    token = _EXECUTING_TASK.set(task_id)
    try:
        result = await executor(
            db, user_id=task.user_id, project_id=task.project_id, payload=task.payload_dict()
        )
    except Exception as exc:  # noqa: BLE001 - 执行失败要落库后继续调度后续任务
        logger.warning("任务执行失败：task=%s kind=%s", task_id, task.kind, exc_info=True)
        await _safe_rollback(db)
        refreshed = await _reload_task(db, task_id)
        if refreshed is not None:
            await finish_task(db, refreshed, exc=exc)
    else:
        refreshed = await _reload_task(db, task_id)
        if refreshed is not None:
            await finish_task(db, refreshed, succeeded=result)
    finally:
        _EXECUTING_TASK.reset(token)


async def run_once(
    db: AsyncSession, executors: Optional[Dict[str, TaskExecutor]] = None
) -> Optional[TaskQueueItem]:
    """领取并执行一个任务；无可执行任务时返回 None。供测试与 worker 循环复用。"""
    task = await claim_next(db)
    if task is None:
        return None
    await execute_claimed(db, task, executors)
    return task


async def worker_loop() -> None:
    """进程内后台调度循环；仅在 ``APP_TASK_QUEUE_ENABLED`` 打开时由 main 启动。"""
    from core.database import db_manager

    interval = max(1, get_env_int(POLL_SECONDS_ENV, default=1))
    while True:
        try:
            await asyncio.sleep(interval)
            if not is_task_queue_enabled():
                continue
            while True:
                async with db_manager.session() as session:
                    task = await run_once(session)
                if task is None:
                    break
        except asyncio.CancelledError:
            break
        except Exception as exc:  # noqa: BLE001 - 调度循环不能因单次异常退出
            logger.warning("任务队列调度循环异常：%s", exc, exc_info=True)
