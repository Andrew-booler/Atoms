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
from typing import Any, Callable, Dict, Optional

from sqlalchemy import select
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
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_FAILED = "failed"
STATUS_EXPIRED = "expired"

RISK_HINT = "该工具会修改外部系统数据，执行前请核对参数与影响范围。"
MESSAGE_PENDING = "该操作需要你确认后才会执行，已提交确认请求。"
MESSAGE_APPROVED = "已确认并执行。"
MESSAGE_REJECTED = "已拒绝该操作，不会执行。"
MESSAGE_FAILED = "确认后执行失败，请稍后重试。"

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


async def list_payload(db: AsyncSession, user_id: str) -> Dict[str, Any]:
    """最近确认记录摘要；开关关闭时返回空列表（不做任何查询）。"""
    if not is_enabled():
        return {"enabled": False, "items": []}
    rows = await db.execute(
        select(ToolConfirmation)
        .where(ToolConfirmation.user_id == user_id)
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
        select(ToolConfirmation).where(
            ToolConfirmation.id == confirmation_id,
            ToolConfirmation.user_id == user_id,
        )
    )
    row = rows.scalars().first()
    if row is None:
        raise NotFoundError(error_codes.TOOL_NOT_FOUND, details={"id": confirmation_id})
    return row


async def _decidable(db: AsyncSession, row: ToolConfirmation) -> None:
    """状态与过期校验：过期先落 ``expired``，其余非 pending 状态一律 409。"""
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
    raise AppError(
        error_codes.TOOL_CONFIRMATION_REQUIRED,
        http_status=409,
        details={"reason": row.status},
    )


async def _fail(db: AsyncSession, row: ToolConfirmation, code: str) -> Dict[str, Any]:
    row.status = STATUS_FAILED
    row.error_code = code
    row.decided_at = _now()
    await db.commit()
    return summary_payload(row)


async def approve(
    db: AsyncSession,
    user_id: str,
    confirmation_id: int,
    *,
    factory: Optional[Callable[[mcp_client.MCPServerConfig], mcp_client.MCPClient]] = None,
) -> Dict[str, Any]:
    """确认并执行一次；执行结果密文落库，失败只记固定错误码。"""
    if not is_enabled():
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)

    row = await _load(db, user_id, confirmation_id)
    await _decidable(db, row)

    try:
        arguments = json.loads(decrypt_api_key(row.params_cipher))
    except Exception:  # noqa: BLE001 - 密文损坏等同于参数不可用
        logger.warning("确认记录 %s 的参数密文无法解密", row.id, exc_info=True)
        return await _fail(db, row, error_codes.TOOL_INPUT_INVALID)
    if not isinstance(arguments, dict) or _digest(arguments) != row.params_hash:
        raise AppError(
            error_codes.TOOL_CONFIRMATION_REQUIRED,
            http_status=409,
            details={"reason": "params_changed"},
        )

    config = next((item for item in mcp_client.server_configs() if item.name == row.server), None)
    if config is None:
        return await _fail(db, row, error_codes.TOOL_SOURCE_UNAVAILABLE)

    client = (factory or mcp_client.StdioMCPClient)(config)
    try:
        output = await client.call_tool(row.tool, arguments)
    except mcp_client.MCPCallError as exc:
        return await _fail(db, row, exc.code)
    except Exception:  # noqa: BLE001 - 执行失败不泄露内部细节
        logger.exception("确认记录 %s 执行写工具失败", row.id)
        return await _fail(db, row, error_codes.TOOL_EXECUTION_FAILED)
    finally:
        try:
            await client.aclose()
        except Exception:  # noqa: BLE001 - 清理失败不影响结论
            logger.warning("关闭写工具连接失败", exc_info=True)

    row.status = STATUS_APPROVED
    row.result_cipher = encrypt_api_key(json.dumps(output, ensure_ascii=False))
    row.decided_at = _now()
    await db.commit()
    logger.info("用户 %s 确认并执行了写工具 %s", user_id, row.alias)
    return summary_payload(row)


async def reject(db: AsyncSession, user_id: str, confirmation_id: int) -> Dict[str, Any]:
    """拒绝：只改状态，绝不执行工具。"""
    if not is_enabled():
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)
    row = await _load(db, user_id, confirmation_id)
    await _decidable(db, row)
    row.status = STATUS_REJECTED
    row.decided_at = _now()
    await db.commit()
    logger.info("用户 %s 拒绝了写工具 %s", user_id, row.alias)
    return summary_payload(row)
