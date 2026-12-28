"""请求关联 ID 的解析、中间件回写与日志注入。"""

import logging
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import request_id
from core.middleware import configure_app_middlewares


def _http_scope(headers: list[tuple[bytes, bytes]] | None = None) -> dict[str, Any]:
    return {
        "type": "http",
        "method": "GET",
        "path": "/probe",
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
    }


async def _no_receive():  # pragma: no cover - 本组用例不消费请求体
    return {"type": "http.request", "body": b"", "more_body": False}


async def _run(app, scope, messages: list[dict[str, Any]]):
    async def send(message):
        messages.append(message)

    await request_id.RequestIDMiddleware(app)(scope, _no_receive, send)


def test_generate_request_id_is_prefixed_and_unique():
    first, second = request_id.generate_request_id(), request_id.generate_request_id()
    assert first.startswith("req_") and len(first) == len("req_") + 32
    assert first != second


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("4f8c1a2b-1c2d-4e5f-8a9b-0c1d2e3f4a5b", "4f8c1a2b-1c2d-4e5f-8a9b-0c1d2e3f4a5b"),
        ("  req_abc  ", "req_abc"),
        ("", None),
        ("   ", None),
        (None, None),
        ("x" * 129, None),
        ("bad value", None),
        ("bad\nvalue", None),
    ],
)
def test_sanitize_request_id_rejects_unsafe_values(value, expected):
    assert request_id.sanitize_request_id(value) == expected


def test_extract_prefers_inbound_request_id_over_traceparent():
    headers = {
        "x-request-id": "gateway-1",
        "traceparent": "00-" + "a" * 32 + "-b" * 8 + "-01",
    }
    assert request_id.extract_request_id(headers) == "gateway-1"


def test_extract_uses_platform_header_when_plain_header_missing():
    assert request_id.extract_request_id({"x-mgx-request-id": "mgx-9"}) == "mgx-9"


def test_extract_falls_back_to_trace_id():
    trace_id = "0123456789abcdef0123456789abcdef"
    headers = {"traceparent": f"00-{trace_id}-00f067aa0ba902b7-01"}
    assert request_id.extract_request_id(headers) == trace_id


def test_extract_ignores_invalid_traceparent_and_zero_trace_id():
    assert request_id.extract_request_id({"traceparent": "bad"}) is None
    assert request_id.extract_request_id({"traceparent": "00-" + "0" * 32 + "-00f067aa0ba902b7-01"}) is None


async def test_middleware_generates_id_writes_header_and_injects_log(caplog):
    request_id.install_request_id_log_factory()
    caplog.set_level(logging.INFO)
    seen: dict[str, Any] = {}
    messages: list[dict[str, Any]] = []

    async def app(scope, receive, send):
        seen["rid"] = request_id.get_request_id()
        logging.getLogger("tests.request_id").info("hello")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    await _run(app, _http_scope(), messages)

    rid = seen["rid"]
    assert rid.startswith("req_")
    assert (b"x-request-id", rid.encode()) in messages[0]["headers"]
    record = next(item for item in caplog.records if item.name == "tests.request_id")
    assert record.request_id == rid
    # 请求结束后上下文必须复位，避免串到后续请求的日志。
    assert request_id.get_request_id() is None
    assert request_id.request_id_or_dash() == request_id.NO_REQUEST_ID


async def test_middleware_reuses_inbound_id():
    seen: dict[str, Any] = {}
    messages: list[dict[str, Any]] = []

    async def app(scope, receive, send):
        seen["rid"] = request_id.get_request_id()
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    await _run(app, _http_scope([(b"x-request-id", b"gateway-42")]), messages)

    assert seen["rid"] == "gateway-42"
    assert messages[0]["headers"] == [(b"x-request-id", b"gateway-42")]


async def test_middleware_keeps_downstream_header_and_ignores_non_http():
    messages: list[dict[str, Any]] = []

    async def app(scope, receive, send):
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"x-request-id", b"downstream")],
            }
        )
        await send({"type": "http.response.body", "body": b"ok"})

    await _run(app, _http_scope(), messages)
    assert messages[0]["headers"] == [(b"x-request-id", b"downstream")]

    called = {"value": False}

    async def ws_app(scope, receive, send):
        called["value"] = True

    await request_id.RequestIDMiddleware(ws_app)({"type": "websocket"}, None, None)
    assert called["value"] is True


def test_configured_app_exposes_request_id_header(monkeypatch):
    monkeypatch.setenv("APP_RATE_LIMIT_IP_PER_MINUTE", "100000")
    app = FastAPI()
    configure_app_middlewares(app)

    @app.get("/ping")
    def ping():
        return {"ok": True}

    with TestClient(app) as client:
        response = client.get("/ping", headers={"X-Request-ID": "trace-me"})

    assert response.headers["x-request-id"] == "trace-me"


def test_error_response_carries_request_id_header_and_body(monkeypatch):
    """统一错误体与响应头同值，前端可直接展示与报障。"""
    monkeypatch.setenv("APP_RATE_LIMIT_IP_PER_MINUTE", "100000")
    from core.exception_handlers import register_exception_handlers
    from core.exceptions import NotFoundError

    app = FastAPI()
    configure_app_middlewares(app)
    register_exception_handlers(app)

    @app.get("/missing")
    def missing():
        raise NotFoundError("STUDIO_PROJECT_NOT_FOUND")

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/missing")

    body = response.json()
    assert body["request_id"] == response.headers["x-request-id"]
    assert body["request_id"].startswith("req_")
    assert body["code"] == "STUDIO_PROJECT_NOT_FOUND"
