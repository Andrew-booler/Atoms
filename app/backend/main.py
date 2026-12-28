import asyncio
import importlib
import logging
import os
import pkgutil
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.routing import APIRouter

from core.config import settings
from core.environment import get_env_bool
from core.exception_handlers import register_exception_handlers
from core.log_redaction import install_sensitive_data_filter
from core.middleware import configure_app_middlewares
from core.request_id import install_request_id_log_factory
from utils.logging_utils import cleanup_old_log_files

try:
    from core.telemetry import RequestSummaryMiddleware
except Exception:  # Telemetry must never prevent the generated app from starting.
    RequestSummaryMiddleware = None

logger = logging.getLogger(__name__)


def setup_logging():
    """Configure the logging system."""
    # 每条日志都带 request_id（不在请求内时为 "-"），必须在任何 handler 之前安装。
    install_request_id_log_factory()
    if os.environ.get("IS_LAMBDA") == "true":
        return

    is_debug = bool(settings.debug)
    level = logging.DEBUG if is_debug else logging.INFO

    # Create the logs directory
    log_dir = "logs"
    os.makedirs(log_dir, exist_ok=True)

    # Aggregate local app logs by calendar day.
    log_date = datetime.now().strftime("%Y%m%d")
    log_file = os.path.join(log_dir, f"app_{log_date}.log")

    # Configure log format
    log_format = "%(asctime)s - %(name)s - %(levelname)s - [%(request_id)s] %(message)s"

    # Configure the root logger
    logging.basicConfig(
        level=level,
        format=log_format,
        handlers=[
            # File handler
            logging.FileHandler(log_file, mode="a", encoding="utf-8"),
            # Console handler
            logging.StreamHandler(),
        ],
    )
    # basicConfig 在已有 handler 时不改 level（测试/嵌入场景），显式设置保证一致。
    logging.getLogger().setLevel(level)
    cleanup_old_log_files(log_dir, current_log_file=log_file)
    install_sensitive_data_filter()

    # Set log levels for specific modules
    if is_debug:
        # 本地开发保留全量 DEBUG（含 SDK 请求帧），便于排查。
        logging.getLogger("uvicorn").setLevel(logging.DEBUG)
        logging.getLogger("fastapi").setLevel(logging.DEBUG)
    else:
        # 生产：全局 INFO；第三方 HTTP/SDK 的请求响应帧是 DEBUG，统一压到 WARNING。
        # 保留 uvicorn.access 的 INFO，访问日志照常输出。
        logging.getLogger("uvicorn").setLevel(logging.INFO)
        logging.getLogger("fastapi").setLevel(logging.INFO)
        for noisy in ("httpx", "httpcore", "openai", "openai._base_client"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("watchfiles").setLevel(logging.WARNING)

    # Log configuration details
    logger = logging.getLogger(__name__)
    logger.info("=== Logging system initialized ===")
    logger.info(f"Log file: {log_file}")
    logger.info("Log level: %s", logging.getLevelName(level))
    logger.info(f"Log date: {log_date}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger = logging.getLogger(__name__)
    logger.info("=== Application startup initiated ===")

    # 认证密钥缺失时启动即失败，禁止静默使用随机密钥。
    from core.auth import ensure_auth_configured

    ensure_auth_configured()

    # 输出提供者必须显式配置（real/mock），缺失或非法启动即失败，禁止静默退化成假模型。
    from core.provider_config import validate_provider_config

    validate_provider_config()

    if not get_env_bool("MGX_IGNORE_MODULE_INIT", default=True):
        # MODULE_IMPORTS_START
        from services.database import close_database, initialize_database, verify_release_isolation
        # MODULE_IMPORTS_END

        # MODULE_STARTUP_START
        await initialize_database()
        await verify_release_isolation()
        # 启动对账自检：只登记 audited 报告，不阻断启动、不自动修（见 services.workspace_selfcheck）。
        from core.database import db_manager
        from services import workspace_selfcheck

        await workspace_selfcheck.run_startup_selfcheck(db_manager.session)
        # MODULE_STARTUP_END
        # AI 调用留档按保留期清理：只删除过期行，失败不阻断启动。
        await _cleanup_ai_call_archive()
        pass

    # 沙箱回收器：启动时清理残留容器，后台定期回收过期执行
    from core.environment import get_env_int
    from services import ai_usage
    from services.execution import ExecutionService

    # 单次真实验证可设置进程级 token 预算；未设置时不影响普通使用。
    validation_budget = get_env_int("STUDIO_VALIDATION_TOKEN_BUDGET", default=0)
    if validation_budget > 0:
        ai_usage.start_process_budget(validation_budget)

    ExecutionService.cleanup_orphan_containers()
    cleanup_interval = get_env_int("SANDBOX_CLEANUP_INTERVAL", default=60)
    cleanup_task = asyncio.create_task(_sandbox_cleanup_loop(cleanup_interval))

    # Phase 12：任务队列默认关闭；打开时启动重启恢复与进程内调度循环。
    from services import task_queue as task_queue_service

    queue_task = None
    if task_queue_service.is_task_queue_enabled():
        from core.database import db_manager

        try:
            async with db_manager.session() as session:
                await task_queue_service.recover_after_restart(session)
        except Exception as exc:  # noqa: BLE001 - 恢复失败不阻断启动
            logger.warning("任务队列重启恢复失败：%s", exc, exc_info=True)
        queue_task = asyncio.create_task(task_queue_service.worker_loop())

    logger.info("=== Application startup completed successfully ===")
    yield
    cleanup_task.cancel()
    try:
        await cleanup_task
    except asyncio.CancelledError:
        pass
    if queue_task is not None:
        queue_task.cancel()
        try:
            await queue_task
        except asyncio.CancelledError:
            pass
    if not get_env_bool("MGX_IGNORE_MODULE_INIT", default=True):
        # MODULE_SHUTDOWN_START
        await close_database()
        # MODULE_SHUTDOWN_END
        pass


async def _cleanup_ai_call_archive() -> None:
    """按保留期清理 AI 调用留档，避免表无限增长（失败只告警，不阻断启动）。"""
    from core.database import db_manager
    from services import ai_call_archive

    try:
        async with db_manager.session() as session:
            removed = await ai_call_archive.cleanup_expired(session)
            await session.commit()
    except Exception as exc:  # noqa: BLE001 - 清理属于运维动作，不得阻断启动
        logger.warning("AI 调用留档清理失败（不阻断启动）：%s", exc)
        return
    if removed:
        logger.info("已清理 %d 条过期 AI 调用留档", removed)


async def _sandbox_cleanup_loop(interval: int) -> None:
    """后台定期回收过期沙箱执行。"""
    import asyncio as _asyncio

    from core.database import db_manager
    from services.execution import ExecutionService

    while True:
        try:
            await _asyncio.sleep(interval)
            async with db_manager.session() as session:
                service = ExecutionService(session)
                count = await service.cleanup_expired()
                if count:
                    logger.info("回收了 %d 个过期沙箱执行", count)
        except asyncio.CancelledError:
            break
        except Exception as exc:  # noqa: BLE001
            logger.warning("沙箱回收循环异常：%s", exc, exc_info=True)


app = FastAPI(
    title="FastAPI Modular Template",
    description="A best-practice FastAPI template with modular architecture",
    version="1.0.0",
    lifespan=lifespan,
)


# MODULE_MIDDLEWARE_START
# 限流 / 请求体上限 / CORS 白名单 / 安全响应头（生产与测试共用装配）
configure_app_middlewares(app)
# MODULE_MIDDLEWARE_END

# Keep request diagnostics outermost so installed module middleware is included.
if RequestSummaryMiddleware is not None:
    app.add_middleware(RequestSummaryMiddleware)


# Auto-discover and include all routers from the local `routers` package
def include_routers_from_package(app: FastAPI, package_name: str = "routers") -> None:
    """Discover and include all APIRouter objects from a package.

    This scans the given package (and subpackages) for module-level variables that
    are instances of FastAPI's APIRouter. It supports "router", "admin_router" names.
    """

    logger = logging.getLogger(__name__)

    try:
        pkg = importlib.import_module(package_name)
    except Exception as exc:  # pragma: no cover - defensive logging
        logger.debug("Routers package '%s' not loaded: %s", package_name, exc)
        return

    discovered: int = 0
    for _finder, module_name, is_pkg in pkgutil.walk_packages(pkg.__path__, pkg.__name__ + "."):
        # Only import leaf modules; subpackages will be walked automatically
        if is_pkg:
            continue
        try:
            module = importlib.import_module(module_name)
        except Exception as exc:  # pragma: no cover - defensive logging
            logger.warning("Failed to import module '%s': %s", module_name, exc)
            continue

        # Check for router variable names: router and admin_router
        for attr_name in ("router", "admin_router"):
            if not hasattr(module, attr_name):
                continue

            attr = getattr(module, attr_name)

            if isinstance(attr, APIRouter):
                app.include_router(attr)
                discovered += 1
                logger.info("Included router: %s.%s", module_name, attr_name)
            elif isinstance(attr, (list, tuple)):
                for idx, item in enumerate(attr):
                    if isinstance(item, APIRouter):
                        app.include_router(item)
                        discovered += 1
                        logger.info("Included router from list: %s.%s[%d]", module_name, attr_name, idx)

    if discovered == 0:
        logger.debug("No routers discovered in package '%s'", package_name)


# Setup logging before router discovery
setup_logging()
include_routers_from_package(app, "routers")
register_exception_handlers(app)


@app.get("/")
def root():
    static_index = os.environ.get("STATIC_DIR", "").strip()
    if static_index:
        index = os.path.join(static_index, "index.html")
        if os.path.isfile(index):
            return FileResponse(index)
    return {"message": "FastAPI Modular Template is running"}


@app.get("/health")
def health_check():
    return {"status": "healthy"}


@app.get("/api/config", include_in_schema=False)
def runtime_config():
    """前端运行时配置：同源部署返回空基址，避免前端硬编码端口。"""
    return {"API_BASE_URL": os.environ.get("VITE_API_BASE_URL", "")}


# 可选静态托管：设置 STATIC_DIR 指向前端构建产物目录后启用（同源单镜像部署）。
_STATIC_DIR = os.environ.get("STATIC_DIR", "").strip()
if _STATIC_DIR and os.path.isdir(_STATIC_DIR):
    from fastapi.staticfiles import StaticFiles

    _assets_dir = os.path.join(_STATIC_DIR, "assets")
    if os.path.isdir(_assets_dir):
        app.mount("/assets", StaticFiles(directory=_assets_dir), name="assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def spa_fallback(full_path: str):
        # 保持 API/健康检查的 404 语义，不被 SPA 兜底吞掉
        if full_path.startswith(("api/", "health")):
            raise HTTPException(status_code=404, detail="Not Found")
        target = os.path.join(_STATIC_DIR, full_path) if full_path else ""
        if full_path and os.path.isfile(target):
            return FileResponse(target)
        index = os.path.join(_STATIC_DIR, "index.html")
        if os.path.isfile(index):
            return FileResponse(index)
        raise HTTPException(status_code=404, detail="Not Found")


def run_in_debug_mode(app: FastAPI):
    """Run the FastAPI app in debug mode with proper asyncio handling.

    This function handles the special case of running in a debugger (PyCharm, VS Code, etc.)
    where asyncio is patched, causing conflicts with uvicorn's asyncio_run.

    It loads environment variables from ../.env and uses asyncio.run() directly
    to avoid uvicorn's asyncio_run conflicts.

    Args:
        app: The FastAPI application instance
    """
    import asyncio
    from pathlib import Path

    import uvicorn
    from dotenv import load_dotenv

    # Load environment variables from ../.env in debug mode
    # If `LOCAL_DEBUG=true` is set, then MetaGPT's `ProjectBuilder.build()` will generate the `.env` file
    env_path = Path(__file__).parent.parent / ".env"
    if env_path.exists():
        load_dotenv(env_path, override=True)
        logger = logging.getLogger(__name__)
        logger.info(f"Loaded environment variables from {env_path}")

    # In debug mode, use asyncio.run() directly to avoid uvicorn's asyncio_run conflicts
    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=int(settings.port),
        log_level="info",
    )
    server = uvicorn.Server(config)
    asyncio.run(server.serve())


if __name__ == "__main__":
    import sys

    import uvicorn

    # Detect if running in debugger (PyCharm, VS Code, etc.)
    # Debuggers patch asyncio which conflicts with uvicorn's asyncio_run
    is_debugging = "pydevd" in sys.modules or (hasattr(sys, "gettrace") and sys.gettrace() is not None)

    if is_debugging:
        run_in_debug_mode(app)
    else:
        # Enable reload in normal mode
        uvicorn.run(
            app,
            host="0.0.0.0",
            port=int(settings.port),
            reload_excludes=["**/*.py"],
        )
