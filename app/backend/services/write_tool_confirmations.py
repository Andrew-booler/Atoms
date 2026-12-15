"""Phase 6 第八块：写工具确认门禁（后端）。

约定：
- ``APP_WRITE_TOOLS_ENABLED`` 默认关闭：关闭时写工具不进入模型 schema，确认接口统一 404。
- 模型请求写工具时**绝不执行**：只落一条 pending 记录并停止本轮；approve 才真正执行。
- 幂等：``user_id + request_key``（请求上下文 + 别名 + 参数哈希）唯一，重复请求返回同一条记录。
- 归属与状态：越权或不存在统一 404；过期、已决策、参数哈希不一致返回 409。
- 不泄露：参数加密存储、只回脱敏摘要；执行失败只记固定错误码，异常只进日志。
"""

import hashlib
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core import error_codes
from core.exceptions import AppError, NotFoundError
from core.user_ai_crypto import decrypt_api_key, encrypt_api_key
from models.tool_confirmation import ToolConfirmation
from services import mcp_client

logger = logging.getLogger(__name__)

FLAG = mcp_client.WRITE_TOOLS_FLAG
TTL_FLAG = "APP_WRITE_TOOL_CONFIRMATION_TTL_SECONDS"
DEFAULT_TTL_SECONDS = 1800
MAX_TTL_SECONDS = 86400
LIST_LIMIT = 20

STATUS_PENDING = "pending"
#: 执行中：已被原子占用、正在调用 MCP；进程崩溃后停留在此时必须人工核对，绝不自动重试。
STATUS_EXECUTING = "executing"
STATUS_SUCCEEDED = "succeeded"
#: 兼容历史 ``approved`` 记录：本批无迁移，沿用同一状态语义。
STATUS_APPROVED = STATUS_SUCCEEDED
STATUS_REJECTED = "rejected"
STATUS_FAILED = "failed"
STATUS_EXPIRED = "expired"

RISK_HINT = "该工具会修改外部系统数据，执行前请核对参数与影响范围。"
MESSAGE_PENDING = "该操作需要你确认后才会执行，已提交确认请求。"
MESSAGE_APPROVED = "已确认并执行。"
MESSAGE_REJECTED = "已拒绝该操作，不会执行。"
MESSAGE_FAILED = "确认后执行失败，请稍后重试。"
MESSAGE_EXECUTING_UNKNOWN = "该操作已有执行记录，执行状态未知，需要人工核对后再处理，不会重复执行。"

#: 摘要里需要打码的字段名（大小写不敏感）。
_SECRET_KEY = re.compile(r"(token|secret|password|passwd|key|credential|auth|signature)", re.I)
_PREVIEW_CHARS = 80


def is_enabled() -> bool:
    raw = os.environ.get(FLAG)
    if raw is None or not raw.strip():
        return False
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _ttl_seconds() -> int:
    raw = os.environ.get(TTL_FLAG, "")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TTL_SECONDS
    return value if 0 < value <= MAX_TTL_SECONDS else DEFAULT_TTL_SECONDS


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    """SQLite 等后端可能返回 naive 时间，统一按 UTC 处理后再比较。"""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _digest(arguments: Dict[str, Any]) -> str:
    canonical = json.dumps(arguments, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _mask(value: Any) -> Any:
    """参数摘要：只保留结构与截断预览，疑似密钥字段一律打码。"""
    if isinstance(value, dict):
        return {
            str(key): "***" if _SECRET_KEY.search(str(key)) else _mask(item) for key, item in list(value.items())[:20]
        }
    if isinstance(value, list):
        return [_mask(item) for item in value[:10]]
    if isinstance(value, str):
        return value if len(value) <= _PREVIEW_CHARS else value[:_PREVIEW_CHARS] + "…"
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return type(value).__name__


def summarize(arguments: Dict[str, Any]) -> Dict[str, Any]:
    return _mask(arguments)


def _request_key(run_id: Optional[str], iteration_id: Optional[int], alias: str, digest: str) -> str:
    return f"{run_id or '-'}:{iteration_id if iteration_id is not None else '-'}:{alias}:{digest}"


def summary_payload(row: ToolConfirmation) -> Dict[str, Any]:
    """接口与模型回注共用的摘要；不含参数原文与执行结果原文。"""
    try:
        arguments = json.loads(row.summary or "{}")
    except ValueError:
        arguments = {}
    return {
        "id": row.id,
        "project_id": row.project_id,
        "iteration_id": row.iteration_id,
        "alias": row.alias,
        "server": row.server,
        "tool": row.tool,
        "status": row.status,
        "risk": row.risk or RISK_HINT,
        "arguments": arguments if isinstance(arguments, dict) else {},
        "error_code": row.error_code,
        "created_at": _aware(row.created_at).isoformat() if row.created_at else None,
        "expires_at": _aware(row.expires_at).isoformat() if row.expires_at else None,
        "decided_at": _aware(row.decided_at).isoformat() if row.decided_at else None,
    }


async def create_pending(
    db: AsyncSession,
    *,
    user_id: str,
    tool: mcp_client.MCPTool,
    arguments: Dict[str, Any],
    project_id: Optional[int] = None,
    iteration_id: Optional[int] = None,
    run_id: Optional[str] = None,
) -> Dict[str, Any]:
    """落一条 pending 记录；同请求同参数幂等，绝不执行工具。"""
    if not is_enabled():
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)

    digest = _digest(arguments)
    request_key = _request_key(run_id, iteration_id, tool.alias, digest)
    rows = await db.execute(
        select(ToolConfirmation).where(
            ToolConfirmation.user_id == user_id,
            ToolConfirmation.request_key == request_key,
        )
    )
    existing = rows.scalars().first()
    if existing is not None:
        return summary_payload(existing)

    row = ToolConfirmation(
        user_id=user_id,
        project_id=project_id,
        iteration_id=iteration_id,
        run_id=run_id,
        request_key=request_key,
        alias=tool.alias,
        server=tool.server,
        tool=tool.name,
        params_cipher=encrypt_api_key(json.dumps(arguments, ensure_ascii=False, sort_keys=True)),
        params_hash=digest,
        summary=json.dumps(summarize(arguments), ensure_ascii=False),
        risk=RISK_HINT,
        status=STATUS_PENDING,
        expires_at=_now() + timedelta(seconds=_ttl_seconds()),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    logger.info("用户 %s 请求写工具 %s，已生成待确认记录 %s", user_id, tool.alias, row.id)
    return summary_payload(row)


async def list_payload(
    db: AsyncSession,
    user_id: str,
    *,
    project_id: Optional[int] = None,
    iteration_id: Optional[int] = None,
    status: Optional[str] = None,
) -> Dict[str, Any]:
    """最近确认记录摘要；开关关闭时返回空列表（不做任何查询）。

    三个过滤条件都是可选的附加条件：不传时保持原有「该用户最近 N 条」语义。
    """
    if not is_enabled():
        return {"enabled": False, "items": []}
    conditions = [ToolConfirmation.user_id == user_id]
    if project_id is not None:
        conditions.append(ToolConfirmation.project_id == project_id)
    if iteration_id is not None:
        conditions.append(ToolConfirmation.iteration_id == iteration_id)
    if status:
        conditions.append(ToolConfirmation.status == status)
    rows = await db.execute(
        select(ToolConfirmation)
        .where(*conditions)
        .order_by(ToolConfirmation.id.desc())
        .limit(LIST_LIMIT)
    )
    return {
        "enabled": True,
        "items": [summary_payload(row) for row in rows.scalars().all()],
    }


async def _load(db: AsyncSession, user_id: str, confirmation_id: int) -> ToolConfirmation:
    """按用户 + 主键读取；越权与不存在都返回 404，避免泄露记录是否存在。"""
    rows = await db.execute(
        select(ToolConfirmation)
        .where(
            ToolConfirmation.id == confirmation_id,
            ToolConfirmation.user_id == user_id,
        )
        # 强制回填：状态可能已被其他请求原子更新，不能复用身份映射里的旧对象。
        .execution_options(populate_existing=True)
    )
    row = rows.scalars().first()
    if row is None:
        raise NotFoundError(error_codes.TOOL_NOT_FOUND, details={"id": confirmation_id})
    return row


async def _decidable(db: AsyncSession, row: ToolConfirmation) -> None:
    """状态与过期校验：过期落 ``expired``；执行中/已决策一律 409，绝不重复执行。"""
    if row.status == STATUS_PENDING:
        expires_at = _aware(row.expires_at)
        if expires_at is not None and expires_at <= _now():
            row.status = STATUS_EXPIRED
            row.decided_at = _now()
            await db.commit()
            raise AppError(
                error_codes.TOOL_CONFIRMATION_REQUIRED,
                http_status=409,
                details={"reason": "expired"},
            )
        return
    if row.status == STATUS_EXECUTING:
        # 进程可能在执行中崩溃：记录保持 executing，只能人工核对，不得自动重试。
        raise AppError(
            error_codes.TOOL_CONFIRMATION_REQUIRED,
            message=MESSAGE_EXECUTING_UNKNOWN,
            http_status=409,
            details={"reason": "executing_unknown"},
        )
    raise AppError(
        error_codes.TOOL_CONFIRMATION_REQUIRED,
        http_status=409,
        details={"reason": row.status},
    )


async def _claim(db: AsyncSession, user_id: str, row: ToolConfirmation) -> None:
    """原子占用：条件更新 ``pending → executing``，只有命中一行的请求能继续执行。

    并发 approve 时其他请求命中 0 行，直接 409；占用状态先独立提交，
    保证进程崩溃后仍能从库里看出“执行已开始、结果未知”。
    """
    started_at = _now().isoformat()
    claimed = await db.execute(
        update(ToolConfirmation)
        .where(
            ToolConfirmation.id == row.id,
            ToolConfirmation.user_id == user_id,
            ToolConfirmation.status == STATUS_PENDING,
        )
        .values(
            status=STATUS_EXECUTING,
            result_cipher=encrypt_api_key(json.dumps({"started_at": started_at})),
        )
    )
    if claimed.rowcount != 1:
        await db.rollback()
        raise AppError(
            error_codes.TOOL_CONFIRMATION_REQUIRED,
            message=MESSAGE_EXECUTING_UNKNOWN,
            http_status=409,
            details={"reason": "executing_unknown"},
        )
    await db.commit()
    # 提交后对象会过期，显式回填，避免后续属性访问触发同步 IO。
    await db.refresh(row)
    row.status = STATUS_EXECUTING


def _result_summary(output: Any) -> Dict[str, Any]:
    """结果摘要：只保留长度、条目数与截断预览，不落执行结果原文。"""
    text = output.get("text") if isinstance(output, dict) else None
    text = text if isinstance(text, str) else ""
    return {
        "text_length": len(text),
        "preview": text[:200],
        "truncated": bool(output.get("truncated")) if isinstance(output, dict) else False,
        "content_items": output.get("content_items") if isinstance(output, dict) else None,
    }


async def _finish(
    db: AsyncSession,
    row: ToolConfirmation,
    *,
    status: str,
    code: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """落最终状态与执行摘要；写失败只回滚并报错，记录留在 executing 等人工核对。"""
    row_id = row.id
    row.status = status
    row.error_code = code
    row.decided_at = _now()
    if payload is not None:
        row.result_cipher = encrypt_api_key(json.dumps(payload, ensure_ascii=False))
    # 提交前生成摘要：commit 之后 ORM 对象可能过期，属性访问会触发同步 IO。
    snapshot = summary_payload(row)
    try:
        await db.commit()
    except Exception:  # noqa: BLE001 - 最终状态写失败必须显式暴露，且绝不退回 pending
        await db.rollback()
        logger.exception("确认记录 %s 的最终状态写入失败，状态保持 executing", row_id)
        raise AppError(
            error_codes.TOOL_EXECUTION_FAILED,
            http_status=500,
            details={"id": row_id, "reason": "state_commit_failed"},
        ) from None
    return snapshot


async def approve(
    db: AsyncSession,
    user_id: str,
    confirmation_id: int,
    *,
    factory: Optional[Callable[[mcp_client.MCPServerConfig], mcp_client.MCPClient]] = None,
) -> Dict[str, Any]:
    """确认并执行一次：``pending → executing → succeeded/failed``。

    执行前的占用是条件更新 + 独立提交，保证并发只有一个赢家；执行开始后
    无论成功、失败还是进程崩溃，都绝不回到 pending 自动重试。
    """
    if not is_enabled():
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)

    row = await _load(db, user_id, confirmation_id)
    await _decidable(db, row)

    try:
        arguments = json.loads(decrypt_api_key(row.params_cipher))
    except Exception:  # noqa: BLE001 - 密文损坏等同于参数不可用
        logger.warning("确认记录 %s 的参数密文无法解密", row.id, exc_info=True)
        return await _finish(
            db,
            row,
            status=STATUS_FAILED,
            code=error_codes.TOOL_INPUT_INVALID,
            payload={
                "started_at": _now().isoformat(),
                "finished_at": _now().isoformat(),
                "error": error_codes.TOOL_INPUT_INVALID,
            },
        )
    if not isinstance(arguments, dict) or _digest(arguments) != row.params_hash:
        raise AppError(
            error_codes.TOOL_CONFIRMATION_REQUIRED,
            http_status=409,
            details={"reason": "params_changed"},
        )

    await _claim(db, user_id, row)
    started_at = _now()

    def _failure(code: str) -> Dict[str, Any]:
        return {
            "started_at": started_at.isoformat(),
            "finished_at": _now().isoformat(),
            "error": code,
        }

    config = next((item for item in mcp_client.server_configs() if item.name == row.server), None)
    if config is None:
        return await _finish(
            db,
            row,
            status=STATUS_FAILED,
            code=error_codes.TOOL_SOURCE_UNAVAILABLE,
            payload=_failure(error_codes.TOOL_SOURCE_UNAVAILABLE),
        )

    client = (factory or mcp_client.StdioMCPClient)(config)
    try:
        output = await client.call_tool(row.tool, arguments)
    except mcp_client.MCPCallError as exc:
        return await _finish(db, row, status=STATUS_FAILED, code=exc.code, payload=_failure(exc.code))
    except Exception:  # noqa: BLE001 - 执行失败不泄露内部细节
        logger.exception("确认记录 %s 执行写工具失败", row.id)
        return await _finish(
            db,
            row,
            status=STATUS_FAILED,
            code=error_codes.TOOL_EXECUTION_FAILED,
            payload=_failure(error_codes.TOOL_EXECUTION_FAILED),
        )
    finally:
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001 - 清理失败不影响结论
            logger.warning("关闭写工具连接失败", exc_info=True)

    logger.info("用户 %s 确认并执行了写工具 %s", user_id, row.alias)
    return await _finish(
        db,
        row,
        status=STATUS_SUCCEEDED,
        payload={
            "started_at": started_at.isoformat(),
            "finished_at": _now().isoformat(),
            "summary": _result_summary(output),
        },
    )


async def reject(db: AsyncSession, user_id: str, confirmation_id: int) -> Dict[str, Any]:
    """拒绝：只改状态，绝不执行工具。"""
    if not is_enabled():
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)
    row = await _load(db, user_id, confirmation_id)
    await _decidable(db, row)
    row.status = STATUS_REJECTED
    row.decided_at = _now()
    snapshot = summary_payload(row)
    await db.commit()
    logger.info("用户 %s 拒绝了写工具 %s", user_id, row.alias)
    return snapshot


#: 恢复上下文注入上限：只放脱敏摘要，按字符截断。
RESUME_MAX_CHARS = 1200
RESUME_NOTICE = (
    "以下写工具已由用户确认执行，结果已注入，不要重复调用同一别名；"
    "其他写操作需要重新请求并由用户确认。"
)
#: 需要阻断别名的状态：已执行、执行中（结果未知，绝不能重复执行）。
RESUME_BLOCKED_STATUSES = (STATUS_SUCCEEDED, STATUS_EXECUTING)
#: 需要注入提示的状态：成功、执行中、失败。
RESUME_NOTE_STATUSES = (STATUS_SUCCEEDED, STATUS_EXECUTING, STATUS_FAILED)


def _decrypt_payload(cipher: Optional[str]) -> Dict[str, Any]:
    """解密执行记录；密文损坏或格式异常时按空摘要处理，绝不抛给调用方。"""
    if not cipher:
        return {}
    try:
        value = json.loads(decrypt_api_key(cipher))
    except Exception:  # noqa: BLE001 - 结果密文不可解密时只当作无摘要
        return {}
    return value if isinstance(value, dict) else {}


async def resume_context(
    db: AsyncSession,
    user_id: str,
    *,
    project_id: Optional[int],
    iteration_id: Optional[int],
) -> Dict[str, Any]:
    """恢复生成所需的工具上下文：已执行写工具的脱敏摘要 + 需要阻断的别名。

    只读取该用户在该项目/Iteration 下的已决策记录，不执行任何工具；
    缺项目或 Iteration 归属时返回空上下文，恢复流程退化为普通重跑。
    """
    empty: Dict[str, Any] = {"text": "", "blocked_aliases": frozenset()}
    if project_id is None or iteration_id is None:
        return empty
    rows = (
        await db.execute(
            select(ToolConfirmation)
            .where(
                ToolConfirmation.user_id == user_id,
                ToolConfirmation.project_id == project_id,
                ToolConfirmation.iteration_id == iteration_id,
                ToolConfirmation.status.in_(RESUME_NOTE_STATUSES),
            )
            .order_by(ToolConfirmation.id)
        )
    ).scalars().all()
    if not rows:
        return empty

    lines: List[str] = [RESUME_NOTICE]
    blocked: set = set()
    #: 同一别名可能有多条记录：成功/执行中优先于失败，避免提示“失败”却已写入。
    seen: Dict[str, tuple] = {}
    for row in rows:
        payload = _decrypt_payload(row.result_cipher)
        summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
        preview = str(summary.get("preview") or "").strip()
        if row.status == STATUS_SUCCEEDED:
            detail = preview or "执行成功（无文本结果）"
            blocked.add(row.alias)
        elif row.status == STATUS_EXECUTING:
            detail = "执行状态未知，需要人工核对，禁止重试"
            blocked.add(row.alias)
        else:
            detail = f"执行失败（{row.error_code or error_codes.TOOL_EXECUTION_FAILED}），未写入"
        previous = seen.get(row.alias)
        if previous is not None and (
            previous[0] in RESUME_BLOCKED_STATUSES or row.status == STATUS_FAILED
        ):
            continue
        seen[row.alias] = (row.status, detail)
    for alias, (_, detail) in seen.items():
        lines.append(f"- {alias}：{detail}")
    text = "\n".join(lines)
    if len(text) > RESUME_MAX_CHARS:
        text = text[:RESUME_MAX_CHARS].rstrip() + "\n…（已裁剪）"
    return {"text": text, "blocked_aliases": frozenset(blocked)}

