#!/usr/bin/env python
# -*- coding: utf-8 -*-
# @Desc   :

import asyncio
import importlib
import os
import pkgutil
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import create_async_engine


def load_env_files() -> None:
    """本地开发时补读 ``app/.env`` 与 ``app/backend/.env``。

    只做补充：已存在的环境变量优先，绝不覆盖；密钥文件只读不入日志。
    缺少 python-dotenv 时静默跳过，避免阻塞 CI 中的显式环境变量用法。
    """
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - 依赖已固定，仅防御
        return
    backend_dir = Path(__file__).resolve().parent.parent
    for candidate in (backend_dir / ".env", backend_dir.parent / ".env"):
        if candidate.is_file():
            load_dotenv(candidate, override=False)


def resolve_database_url() -> str:
    """按优先级解析连接串：alembic.ini → ALEMBIC_DATABASE_URL → DATABASE_URL。"""
    configured = (config.get_main_option("sqlalchemy.url") or "").strip().strip('"').strip("'")
    for candidate in (
        configured,
        os.environ.get("ALEMBIC_DATABASE_URL", "").strip(),
        os.environ.get("DATABASE_URL", "").strip(),
    ):
        if candidate:
            return candidate
    raise RuntimeError(
        "未找到数据库连接串：请在 app/.env 或 app/backend/.env 配置 DATABASE_URL，"
        "或设置 ALEMBIC_DATABASE_URL 后重试。"
    )


def clear_backend_import_cache():
    roots = ("core.database", "models")
    prefixes = tuple(f"{root}." for root in roots)
    for module_name in list(sys.modules):
        if module_name in roots or module_name.startswith(prefixes):
            sys.modules.pop(module_name, None)
    importlib.invalidate_caches()


clear_backend_import_cache()
from core.database import Base, prepare_async_database_url
import models

# Automatically import all ORM models under Models
for _, module_name, _ in pkgutil.iter_modules(models.__path__):
    importlib.import_module(f"{models.__name__}.{module_name}")

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

load_env_files()

target_metadata = Base.metadata


def alembic_include_object(object, name, type_, reflected, compare_to):
    # type_ can be 'table', 'index', 'column', 'constraint'
    # Auth tables are part of target_metadata and are managed by Alembic.
    # Keep only the legacy session table outside migration ownership.
    if type_ == "table" and name in ["sessions"]:
        return False
    return True


async def run_migrations_online():
    # env.py 使用异步引擎：同步写法（postgresql://、postgresql+psycopg2://）会由
    # prepare_async_database_url 统一换成 asyncpg，无需再装同步驱动。
    database_url = prepare_async_database_url(resolve_database_url())
    connectable = create_async_engine(database_url, poolclass=pool.NullPool)
    async with connectable.connect() as connection:
        await connection.run_sync(
            lambda sync_conn: context.configure(
                connection=sync_conn,
                target_metadata=target_metadata,
                compare_type=True,
                compare_server_default=True,
                include_object=alembic_include_object,
            )
        )
        async with connection.begin():
            await connection.run_sync(lambda sync_conn: context.run_migrations())
    await connectable.dispose()


def run_migrations():
    try:
        # If there is no event loop currently, use asyncio.run directly
        loop = asyncio.get_running_loop()
        loop.create_task(run_migrations_online())
    except RuntimeError:
        asyncio.run(run_migrations_online())


run_migrations()
