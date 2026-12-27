import logging

from sqlalchemy import text

from core import error_codes
from core.bootstrap import validate_schema_meta_identity
from core.database import db_manager
from core.environment import get_env_bool
from core.exceptions import AppError

logger = logging.getLogger(__name__)


async def check_database_health() -> bool:
    """Check if database is healthy"""
    try:
        async with db_manager.session() as session:
            await session.execute(text("SELECT 1"))
            return True
    except Exception as e:
        logger.error(f"Database health check failed: {e}")
        return False


async def _verify_release_isolation(session) -> None:
    """启动隔离：只认自己的库与产物根，指向 1.x 库或被旧数据污染则拒绝启动。

    - 无 ``schema_meta``（表缺失或空行）：旧库或尚未初始化 → 拒绝。
    - ``release/namespace/schema_version`` 与配置不一致 → 拒绝。
    - ``studio_versions`` 仍含 ``artifact_html`` 列：被 1.x 形状污染 → 拒绝。
    """
    try:
        result = await session.execute(
            text("SELECT release, namespace, schema_version FROM schema_meta ORDER BY id LIMIT 1")
        )
        row = result.first()
    except Exception as exc:  # 表不存在 = 指向 1.x 库
        logger.error("schema_meta 缺失，拒绝启动：%s", exc)
        raise AppError(
            error_codes.DB_SCHEMA_META_MISSING, details={"reason": "schema_meta_table_missing"}
        ) from exc
    if row is None:
        raise AppError(error_codes.DB_SCHEMA_META_MISSING, details={"reason": "schema_meta_empty"})

    validate_schema_meta_identity(release_value=row[0], namespace_value=row[1], schema_version=row[2])

    try:
        legacy = await session.execute(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_name = 'studio_versions' AND column_name = 'artifact_html'"
            )
        )
        if legacy.first() is not None:
            raise AppError(
                error_codes.DB_NAMESPACE_MISMATCH, details={"reason": "legacy_artifact_html"}
            )
    except AppError:
        raise
    except Exception:  # studio_versions 尚未创建等非污染情形，交由后续迁移/流程处理
        pass


async def verify_release_isolation() -> None:
    """启动隔离：连接并校验 schema_meta 与当前配置一致（ADR-0050）。

    与 initialize_database 分离：连接与校验是两个独立步骤，便于测试与单独关闭。
    """
    async with db_manager.session() as session:
        await _verify_release_isolation(session)


async def initialize_database():
    """Eagerly initialize the runtime database connection when enabled."""
    # Legacy flag compatibility: only a true value skips startup; false or unset continues.
    if get_env_bool("MGX_IGNORE_INIT_DB", default=False):
        logger.info("Database startup initialization disabled")
        return
    await db_manager.ensure_connected()


async def close_database():
    """Close database connections"""
    await db_manager.close_db()
