from unittest.mock import AsyncMock, MagicMock

import pytest

from core import error_codes
from core.exceptions import AppError
from services.database import _verify_release_isolation


def _result(rows):
    result = MagicMock()
    result.first.return_value = rows[0] if rows else None
    return result


def _session(schema_meta_row, *, legacy_artifact_html=False, schema_meta_raises=None):
    session = AsyncMock()
    if schema_meta_raises is not None:
        session.execute.side_effect = [schema_meta_raises]
        return session
    legacy = [(1,)] if legacy_artifact_html else []
    session.execute.side_effect = [_result([schema_meta_row] if schema_meta_row else []), _result(legacy)]
    return session


async def test_verify_release_isolation_ok():
    session = _session(("2.0", "atoms2", 1))
    await _verify_release_isolation(session)


async def test_verify_release_isolation_table_missing():
    session = _session(None, schema_meta_raises=RuntimeError("relation schema_meta does not exist"))
    with pytest.raises(AppError) as exc_info:
        await _verify_release_isolation(session)
    assert exc_info.value.code == error_codes.DB_SCHEMA_META_MISSING


async def test_verify_release_isolation_empty():
    session = _session(None)
    with pytest.raises(AppError) as exc_info:
        await _verify_release_isolation(session)
    assert exc_info.value.code == error_codes.DB_SCHEMA_META_MISSING


async def test_verify_release_isolation_release_mismatch(monkeypatch):
    monkeypatch.setenv("APP_RELEASE", "2.0")
    session = _session(("1.x", "atoms2", 1))
    with pytest.raises(AppError) as exc_info:
        await _verify_release_isolation(session)
    assert exc_info.value.code == error_codes.DB_RELEASE_MISMATCH


async def test_verify_release_isolation_legacy_artifact_html(monkeypatch):
    monkeypatch.setenv("APP_RELEASE", "2.0")
    monkeypatch.setenv("APP_DATA_NAMESPACE", "atoms2")
    monkeypatch.setenv("APP_SCHEMA_VERSION", "1")
    session = _session(("2.0", "atoms2", 1), legacy_artifact_html=True)
    with pytest.raises(AppError) as exc_info:
        await _verify_release_isolation(session)
    assert exc_info.value.code == error_codes.DB_NAMESPACE_MISMATCH
