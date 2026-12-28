"""请求关联 ID：入站复用、缺失自造、回写响应头、注入本请求所有日志行。

规则（见 ADR-0055）：
- 入站带 ``x-request-id`` / ``x-mgx-request-id`` 时逐字复用（治理网关/平台已发号）；
- 只有 ``traceparent`` 时取其中的 trace-id（32 位十六进制）作为 request_id；
- 都没有则自造 ``req_<32 位十六进制>``；
- 一律回写响应头 ``X-Request-ID``（下游已显式写过则不覆盖），并进统一错误体；
- 通过 LogRecord 工厂把 request_id 挂到每条日志记录上，日志格式串可直接引用
  ``%(request_id)s``；过滤/格式化发生在 handler 之前，因此不会因缺少该字段抛错。

本模块不记录任何入站头原文，非法值直接丢弃并改用自造 ID。
"""

from __future__ import annotations

import contextvars
import logging
import re
import uuid
from typing import Any, Optional

#: 对外的响应头名（CORS 需 expose 该头，前端才能读取）。
REQUEST_ID_HEADER = "X-Request-ID"
#: 响应头的小写字节形式，用于在 ASGI 层判断是否已写入。
_HEADER_BYTES = REQUEST_ID_HEADER.lower().encode("latin-1")
#: 入站可复用的头，按优先级排列；``x-mgx-request-id`` 是平台网关注入的。
_INBOUND_HEADERS = ("x-request-id", "x-mgx-request-id")
_TRACEPARENT = re.compile(r"^[0-9a-fA-F]{2}-([0-9a-fA-F]{32})-[0-9a-fA-F]{16}-[0-9a-fA-F]{2}$")
#: 只接受短、可打印、无分隔歧义的字符，避免日志注入与响应头异常。
_SAFE = re.compile(r"^[A-Za-z0-9._:\-]{1,128}$")
#: 日志里没有请求上下文时的占位符。
NO_REQUEST_ID = "-"

_current: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "request_id", default=None
)
_factory_installed = False


def generate_request_id() -> str:
    """自造 request_id：前缀便于日志检索，长度固定。"""
    return f"req_{uuid.uuid4().hex}"


def sanitize_request_id(value: Any) -> Optional[str]:
    """校验入站值；不合法（超长、含控制字符、空）一律返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    return text if _SAFE.fullmatch(text) else None


def _headers(scope: dict[str, Any]) -> dict[str, str]:
    return {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers") or []
    }


def extract_request_id(headers: dict[str, str]) -> Optional[str]:
    """按优先级从入站头解析 request_id；无法解析时返回 None。"""
    for name in _INBOUND_HEADERS:
        candidate = sanitize_request_id(headers.get(name))
        if candidate:
            return candidate
    traceparent = (headers.get("traceparent") or "").split(",", 1)[0].strip()
    match = _TRACEPARENT.fullmatch(traceparent)
    if match and match.group(1) != "0" * 32:
        return match.group(1).lower()
    return None


def get_request_id() -> Optional[str]:
    """当前请求的 request_id；不在请求内时为 None。"""
    return _current.get()


def request_id_or_dash() -> str:
    return get_request_id() or NO_REQUEST_ID


def install_request_id_log_factory() -> None:
    """让每条日志记录都带 ``request_id`` 属性（默认占位符）。

    挂在 LogRecord 工厂而不是 handler 过滤器上：pytest 的 caplog、uvicorn 的
    handler、后续新增的 handler 都不需要单独加过滤器，格式串也不会缺字段。
    """
    global _factory_installed
    if _factory_installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        record.request_id = request_id_or_dash()
        return record

    logging.setLogRecordFactory(factory)
    _factory_installed = True


class RequestIDMiddleware:
    """纯 ASGI 中间件：在同一个任务上下文里设置 request_id。

    不用 ``BaseHTTPMiddleware``：它把下游放进独立任务，ContextVar 在子任务里
    可见但在响应收尾阶段的可见性依赖实现细节；纯 ASGI 能保证路由、异常处理器
    与日志过滤器读到同一个值。
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id = extract_request_id(_headers(scope)) or generate_request_id()
        token = _current.set(request_id)

        async def send_with_header(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or [])
                if not any(key.lower() == _HEADER_BYTES for key, _value in headers):
                    headers.append((_HEADER_BYTES, request_id.encode("latin-1")))
                    message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_header)
        except BaseException:
            # 兜底 500 由 ServerErrorMiddleware 生成本中间件之外，那里读不到已复位
            # 的上下文就会丢失关联 ID；异常路径保留 request_id 供错误体使用。
            # ASGI 每个请求独占任务上下文，下一次请求会在入口重新赋值。
            raise
        else:
            _current.reset(token)


__all__ = [
    "NO_REQUEST_ID",
    "REQUEST_ID_HEADER",
    "RequestIDMiddleware",
    "extract_request_id",
    "generate_request_id",
    "get_request_id",
    "install_request_id_log_factory",
    "request_id_or_dash",
    "sanitize_request_id",
]
