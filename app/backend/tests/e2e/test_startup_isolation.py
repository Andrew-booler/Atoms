"""启动隔离 e2e：真实 PostgreSQL 上验证「空库可启动、指向 1.x 库拒绝启动」。

依赖本机 PostgreSQL（127.0.0.1:5432, postgres/postgres）；不可用时跳过。
"""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from core import error_codes
from core.exceptions import AppError
from services.database import _verify_release_isolation

ADMIN_URL = "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/postgres"


async def _pg_available() -> bool:
    try:
        engine = create_async_engine(ADMIN_URL)
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        await engine.dispose()
        return True
    except Exception:
        return False


async def _create_db(name: str) -> None:
    engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS {name}'))
        await conn.execute(text(f'CREATE DATABASE {name}'))
    await engine.dispose()


async def _drop_db(name: str) -> None:
    engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        await conn.execute(text(f'DROP DATABASE IF EXISTS {name}'))
    await engine.dispose()


async def _prepare_legacy(name: str) -> None:
    await _create_db(name)
    engine = create_async_engine(f"postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/{name}")
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE studio_versions ("
                "id SERIAL PRIMARY KEY, user_id VARCHAR NOT NULL, project_id INTEGER NOT NULL, "
                "version_no INTEGER NOT NULL, artifact_html TEXT NOT NULL)"
            )
        )
    await engine.dispose()


async def _prepare_2_0(name: str) -> None:
    await _create_db(name)
    engine = create_async_engine(f"postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/{name}")
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE schema_meta ("
                "id SERIAL PRIMARY KEY, release VARCHAR(16) NOT NULL, "
                "namespace VARCHAR(32) NOT NULL, schema_version INTEGER NOT NULL)"
            )
        )
        await conn.execute(
            text("INSERT INTO schema_meta (release, namespace, schema_version) VALUES ('2.0', 'atoms2', 1)")
        )
    await engine.dispose()


@pytest.mark.asyncio
async def test_empty_2_0_db_starts(tmp_path):
    if not await _pg_available():
        pytest.skip("PostgreSQL 不可用")
    name = "atoms2_e2e_empty"
    await _prepare_2_0(name)
    try:
        engine = create_async_engine(f"postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/{name}")
        async with engine.connect() as conn:
            await _verify_release_isolation(conn)
        await engine.dispose()
    finally:
        await _drop_db(name)


@pytest.mark.asyncio
async def test_legacy_1x_db_rejected(tmp_path):
    if not await _pg_available():
        pytest.skip("PostgreSQL 不可用")
    name = "atoms2_e2e_legacy"
    await _prepare_legacy(name)
    try:
        engine = create_async_engine(f"postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/{name}")
        async with engine.connect() as conn:
            with pytest.raises(AppError) as exc_info:
                await _verify_release_isolation(conn)
        assert exc_info.value.code == error_codes.DB_SCHEMA_META_MISSING
        await engine.dispose()
    finally:
        await _drop_db(name)
