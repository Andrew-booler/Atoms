"""接口集成测试夹具：进程内 ASGI + 真实 PostgreSQL，AI 边界仍由受控提供者。

默认给每个 pytest 进程分配独立 schema ``studio_test_api_<pid>``：两个测试进程
若共用同一 schema，会互相 DROP/CREATE/TRUNCATE 同一组表，既触发 PostgreSQL
``deadlock detected``，也会把对方刚写入的队列任务/项目清空（表现为 worker
取不到任务或响应缺字段）。需要固定 schema 时用 ``STUDIO_TEST_SCHEMA`` 覆盖，
并发运行时仍须各自使用唯一名称。PostgreSQL 不可用时跳过整组。

临时目录按 docs/工程规范/测试组织与覆盖.md §9 的约定落在
``ATOMS_TEST_TMP_ROOT``（默认 ``%TEMP%\\atoms-tests``）下，由
``testing/temp_workspace.py`` 统一管理：产物根跨用例、跨运行复用，项目仓库不再
每例新建并整棵删除；用例级的临时目录与沙箱工作区每例结束永久删除。
"""
import asyncio
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import text

from testing import temp_workspace as tmpws

#: 未显式指定时按进程号隔离；会话结束时回收该 schema。
_AUTO_SCHEMA = "STUDIO_TEST_SCHEMA" not in os.environ
os.environ.setdefault("STUDIO_TEST_SCHEMA", f"studio_test_api_{os.getpid()}")
#: 产物根跨运行复用（仓库骨架与对象库），用例之间原地重置；见 temp_workspace.artifacts_root。
os.environ.setdefault("ARTIFACT_ROOT", str(tmpws.artifacts_root()))
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@127.0.0.1:5432/postgres",
)
os.environ.setdefault("APP_AUTH_SECRET", "test-auth-secret")
# 集成测试通过同一份配置切到假实现（走既有 provider 接口），端点代码不判断"是否测试"。
os.environ.setdefault("APP_PROVIDER", "mock")
# 真实浏览器（Playwright）子进程的临时目录也收敛到会话根，浏览器 profile 不再散落在
# %TEMP%。先显式冻结本进程的 tempfile 缓存（gettempdir 只在首次调用时取值），
# 之后改 TMP/TEMP 只影响子进程，不影响 pytest 自己的 tmp_path。
tempfile.gettempdir()
os.environ["TMP"] = str(tmpws.session_subdir("playwright-tmp"))
os.environ["TEMP"] = os.environ["TMP"]

from core.auth import create_access_token  # noqa: E402
from core.database import get_db  # noqa: E402
from core.exception_handlers import register_exception_handlers  # noqa: E402
from core.middleware import configure_app_middlewares  # noqa: E402
from routers import auth, health, user_ai, user_tools, user_usage  # noqa: E402
from routers import settings as settings_router  # noqa: E402
from testing import studio_app as host  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def isolated_test_schema():
    """会话结束后回收自动创建的 schema（临时目录由根 conftest 统一删除）。"""
    yield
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
async def client(request):
    # 先探测 PostgreSQL 可用性，避免连接失败伪装成用例失败。
    try:
        async with host.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        pytest.skip("PostgreSQL 不可用，跳过接口集成测试")

    # 用例级目录：沙箱工作区按用例隔离，用例结束后整目录永久删除（不进回收站）。
    # 产物根不在这里：它在会话内复用，由测试宿主的 /__test/reset 原地重置
    # （数据库 RESTART IDENTITY 会复用项目 id，重置保证用例之间互不污染）。
    case = tmpws.case_dir(request.node.nodeid)
    previous_sandbox = os.environ.get("SANDBOX_ROOT")
    os.environ["SANDBOX_ROOT"] = str(case / "sandbox")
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
        if previous_sandbox is None:
            os.environ.pop("SANDBOX_ROOT", None)
        else:
            os.environ["SANDBOX_ROOT"] = previous_sandbox
        tmpws.remove_tree(case)


@pytest.fixture
def test_user_id() -> str:
    return host.TEST_USER_ID


@pytest.fixture
def other_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(host.OTHER_USER_ID)}"}


@pytest.fixture
def admin_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_token(host.ADMIN_USER_ID)}"}
