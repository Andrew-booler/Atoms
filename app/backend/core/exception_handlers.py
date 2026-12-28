"""全局异常处理器注册。

统一契约：{"code": DOMAIN_REASON, "message": 中文文案, "request_id": "...", "details": {...}?}
``request_id`` 与响应头 ``X-Request-ID`` 同值，用户报障时可直接对上日志；
未装配请求关联中间件时（例如单测里临时搭的 app）取占位符 ``-``。
生产入口（main.py）与接口测试宿主都通过 register_exception_handlers 注册，
避免测试与线上契约漂移。
"""

import json
import logging
import traceback

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from core.error_codes import (
    ERROR_MESSAGES,
    HTTP_STATUS_CODES,
    INTERNAL_ERROR,
    INTERNAL_PROVIDER_FAILED,
    INTERNAL_VALIDATION_FAILED,
)
from core.exceptions import AppError, ProviderError
from core.log_redaction import mask_email, redact_sensitive_text
from core.request_id import NO_REQUEST_ID, REQUEST_ID_HEADER, request_id_or_dash
from services.aihub import AllProvidersFailedError

logger = logging.getLogger(__name__)

_AUTH_VALIDATION_PATHS = ("/api/v1/auth/login", "/api/v1/auth/register")


def _auth_validation_message(path: str, errors: list[dict]) -> str | None:
    """认证接口的校验失败返回具体原因，避免只提示“请求参数有误”。"""
    if not any(path.startswith(prefix) for prefix in _AUTH_VALIDATION_PATHS):
        return None
    for item in errors:
        loc = [str(part) for part in item.get("loc", ())]
        field = loc[-1] if loc else ""
        error_type = item.get("type") or ""
        ctx = item.get("ctx") or {}
        if field == "email":
            return "请输入有效的邮箱地址。"
        if field == "password":
            if error_type == "missing":
                return "请输入密码。"
            if error_type == "string_too_short":
                min_length = ctx.get("min_length", 8)
                return f"密码至少需要 {min_length} 个字符。"
            if error_type == "string_too_long":
                return "密码长度超出限制，请缩短后重试。"
            return "密码格式不正确，请检查后重试。"
        if field == "name" and error_type == "string_too_long":
            return "昵称不能超过 255 个字符。"
    return None


def _masked_email_from_body(raw: bytes) -> str:
    """从请求体中尽力提取邮箱并脱敏；解析失败时返回占位符。"""
    try:
        payload = json.loads(raw) if raw else None
    except (ValueError, UnicodeDecodeError):
        return mask_email(None)
    if isinstance(payload, dict) and isinstance(payload.get("email"), str):
        return mask_email(payload["email"])
    return mask_email(None)


def _error_response(code: str, message: str, http_status: int, details: dict | None = None) -> JSONResponse:
    request_id = request_id_or_dash()
    content: dict = {"code": code, "message": message, "request_id": request_id}
    if details:
        content["details"] = details
    headers = {REQUEST_ID_HEADER: request_id} if request_id != NO_REQUEST_ID else None
    return JSONResponse(status_code=http_status, content=content, headers=headers)


async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    logger.warning("%s %s -> %s (%s)", request.method, request.url.path, exc.code, exc.http_status)
    return _error_response(exc.code, exc.message, exc.http_status, exc.details)


async def all_providers_failed_handler(request: Request, exc: AllProvidersFailedError) -> JSONResponse:
    details = {
        "providers": [
            {"provider": failure.provider, "model": failure.model, "reason": failure.reason}
            for failure in exc.failures
        ]
    }
    error = ProviderError(INTERNAL_PROVIDER_FAILED, details=details)
    return await app_error_handler(request, error)


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = exc.errors()
    fields = []
    for item in errors:
        loc = ".".join(str(part) for part in item.get("loc", ()))
        if loc:
            fields.append(loc)
    try:
        raw_body = await request.body()
    except Exception:  # pragma: no cover - 请求体不可读时仍要返回统一错误
        raw_body = b""
    logger.warning(
        "%s %s -> %s fields=%s email=%s",
        request.method,
        request.url.path,
        INTERNAL_VALIDATION_FAILED,
        fields,
        _masked_email_from_body(raw_body),
    )
    message = _auth_validation_message(request.url.path, errors) or ERROR_MESSAGES[INTERNAL_VALIDATION_FAILED]
    return _error_response(
        INTERNAL_VALIDATION_FAILED,
        message,
        status.HTTP_422_UNPROCESSABLE_ENTITY,
        {"fields": fields} if fields else None,
    )


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = HTTP_STATUS_CODES.get(exc.status_code, INTERNAL_ERROR)
    logger.info("%s %s -> HTTP %s 映射为 %s", request.method, request.url.path, exc.status_code, code)
    return _error_response(code, ERROR_MESSAGES[code], exc.status_code)


async def general_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.error(
        "未处理异常 %s %s: %s: %s\n%s",
        request.method,
        request.url.path,
        type(exc).__name__,
        redact_sensitive_text(str(exc)),
        redact_sensitive_text(traceback.format_exc()),
    )
    return _error_response(
        INTERNAL_ERROR,
        ERROR_MESSAGES[INTERNAL_ERROR],
        status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """注册统一异常处理器；调用方需在 include_router 之后调用。"""

    app.add_exception_handler(AppError, app_error_handler)
    app.add_exception_handler(AllProvidersFailedError, all_providers_failed_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(Exception, general_exception_handler)
