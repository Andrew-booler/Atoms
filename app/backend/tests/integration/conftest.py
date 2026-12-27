"""接口集成测试夹具：进程内 ASGI + 真实 PostgreSQL，AI 边界仍由受控提供者。

默认给每个 pytest 进程分配独立 schema ``studio_test_api_<pid>``：两个测试进程
若共用同一 schema，会互相 DROP/CREATE/TRUNCATE 同一组表，既触发 PostgreSQL
``deadlock detected``，也会把对方刚写入的队列任务/项目清空（表现为 worker
取不到任务或响应缺字段）。需要固定 schema 时用 ``STUDIO_TEST_SCHEMA`` 覆盖，
并发运行时仍须各自使用唯一名称。PostgreSQL 不可用时跳过整组。
"""
import asyncio
import os
import shutil
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import text

#: 未显式指定时按进程号隔离；会话结束时回收该 schema 与沙箱工作区。
_AUTO_SCHEMA = "STUDIO_TEST_SCHEMA" not in os.environ
os.environ.setdefault("STUDIO_TEST_SCHEMA", f"studio_test_api_{os.getpid()}")
#: 测试宿主会清空 SANDBOX_ROOT 下的全部工作区；按进程隔离，避免并发的
#: 另一轮测试删掉本轮正在使用的预览文件。
_AUTO_SANDBOX_ROOT = "SANDBOX_ROOT" not in os.environ
os.environ.setdefault(
    "SANDBOX_ROOT",
    str(Path(tempfile.gettempdir()) / f"atoms_sandbox_test_{os.getpid()}"),
)
#: 产物根同样按进程隔离；每例开始由测试宿主清空，避免 RESTART IDENTITY 复用项目 id 时
#: 撞上上一例遗留的版本 tag。
os.environ.setdefault(
    "ARTIFACT_ROOT",
    str(Path(tempfile.gettempdir()) / f"atoms2_artifacts_test_{os.getpid()}"),
)
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/postgres",
)
os.environ.setdefault("APP_AUTH_SECRET", "test-auth-secret")
# 集成测试通过同一份配置切到假实现（走既有 provider 接口），端点代码不判断"是否测试"。
os.environ.setdefault("APP_PROVIDER", "mock")

from core.auth import create_access_token  # noqa: E402
from core.database import get_db  # noqa: E402
from core.exception_handlers import register_exception_handlers  # noqa: E402
from core.middleware import configure_app_middlewares  # noqa: E402
from routers import auth, health, user_ai, user_tools, user_usage  # noqa: E402
from routers import settings as settings_router  # noqa: E402
from testing import studio_app as host  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def isolated_test_schema():
    """会话结束后回收自动创建的 schema 与沙箱工作区。"""
    yield
    if _AUTO_SANDBOX_ROOT:
        shutil.rmtree(os.environ["SANDBOX_ROOT"], ignore_errors=True)
    # 产物根按进程隔离，会话结束一并回收（仓库是 Git 权威记录，测试内可随时重建）。
    if "ARTIFACT_ROOT" in os.environ:
        shutil.rmtree(os.environ["ARTIFACT_ROOT"], ignore_errors=True)
    if not _AUTO_SCHEMA:
        return

    async def _drop() -> None:
        async with host.engine.begin() as connection:
            await connection.execute(
                text(f'DROP SCHEMA IF EXISTS "{host.SCHEMA}" CASCADE')
            )
        await host.engine.dispose()

    try:
        asyncio.run(_drop())
    except Exception:  # noqa: BLE001 - PostgreSQL 不可用时用例已跳过，清理失败不得改写结果
        pass


def _token(user_id: str) -> str:
    return create_access_token({"sub": user_id})


def _api_app() -> FastAPI:
    """认证/健康/配置接口的测试宿主，复用同一 schema 与数据库会话。"""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with host.engine.begin() as connection:
            await host.rebuild_schema(connection)
        yield
        # 逐例释放连接池，避免连接被带到下一条用例的新事件循环（与测试宿主 lifespan 一致）。
        await host.engine.dispose()

    app = FastAPI(lifespan=lifespan)
    configure_app_middlewares(app)
    app.dependency_overrides[get_db] = host.database
    app.include_router(auth.router)
    app.include_router(health.router)
    app.include_router(settings_router.router)
    app.include_router(user_ai.router)
    app.include_router(user_tools.router)
    app.include_router(user_usage.router)
    register_exception_handlers(app)
    return app


@pytest_asyncio.fixture
async def api_client():
    """认证/健康/配置接口的进程内客户端；PostgreSQL 不可用时跳过。"""
    try:
        async with host.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        pytest.skip(f"PostgreSQL 不可用，跳过接口集成测试: {exc}")

    app = _api_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac


@pytest_asyncio.fixture
async def client():
    # 先探测 PostgreSQL 可用性，避免连接失败伪装成用例失败。
    try:
        async with host.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        pytest.skip("PostgreSQL 不可用，跳过接口集成测试")

    # 每例独立产物根：数据库 RESTART IDENTITY 会复用项目 id，若复用同一目录会撞上
    # 上一例遗留的版本 tag；独立目录同时避开 Windows 下沙箱占用文件导致的清理残留。
    artifact_root = Path(tempfile.mkdtemp(prefix="atoms2_art_")) / "root"
    previous_root = os.environ.get("ARTIFACT_ROOT")
    os.environ["ARTIFACT_ROOT"] = str(artifact_root)
    headers = {"Authorization": f"Bearer {_token(host.TEST_USER_ID)}"}
    try:
        async with host.lifespan(host.app):
            transport = httpx.ASGITransport(app=host.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test", headers=headers
            ) as ac:
                reset = await ac.post("/__test/reset")
                assert reset.status_code == 200
                yield ac
    finally:
        if previous_root is None:
            os.environ.pop("ARTIFACT_ROOT", None)
        else:
            os.environ["ARTIFACT_ROOT"] = previous_root
        shutil.rmtree(artifact_root.parent, ignore_errors=True)


@pytest.fixture
def test_user_id() -> str:
    return host.TEST_USER_ID


@pytest.fixture
def other_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(host.OTHER_USER_ID)}"}


@pytest.fixture
def admin_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(host.ADMIN_USER_ID)}"}
