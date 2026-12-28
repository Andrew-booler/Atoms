"""仅测试宿主，不进入生产自动发现路由；复用Atoms Cloud业务实现。"""
import asyncio
import os
import re
import shutil
import stat
from contextlib import asynccontextmanager, contextmanager
from copy import deepcopy
from pathlib import Path

from fastapi import FastAPI, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from core.database import get_db
from core.exception_handlers import register_exception_handlers
from core.middleware import configure_app_middlewares
from models.acceptance_decision import AcceptanceDecision
from models.acceptance_repair import AcceptanceRepair
from models.acceptance_report import AcceptanceReport
from models.agent_handoffs import AgentHandoff
from models.ai_call_records import AiCallRecord
from models.ai_usage import AiUsageRecord
from models.auth import User
from models.build_events import BuildEvent
from models.execution import Execution
from models.project_context import ProjectContext, ProjectKnowledge
from models.studio_contract_revision import StudioContractRevision
from models.studio_iteration_steps import StudioIterationStep
from models.studio_iterations import StudioIteration
from models.task_queue import TaskQueueItem
from models.tool_confirmation import ToolConfirmation
from models.user_ai_config import UserAIConfig
from models.user_tool_setting import UserToolSetting
from models.workspace_repairs import WorkspaceRepairs
from routers import studio, tool_confirmations, user_ai, user_tools, user_usage
from services import studio_output
from services.execution import ExecutionService

# 集成宿主默认放开限流阈值，避免用例内多次生成被误伤；限流专项用例会临时调低。
os.environ.setdefault("APP_RATE_LIMIT_GENERATION_PER_MINUTE", "100000")
os.environ.setdefault("APP_RATE_LIMIT_IP_PER_MINUTE", "100000")
# 测试宿主通过配置切到假实现，且以 provider 注入方式安装受控实现（见 controlled_provider）。
os.environ.setdefault("APP_PROVIDER", "mock")

SCHEMA = os.environ.get("STUDIO_TEST_SCHEMA", "studio_test_t1")
TEST_USER_ID = "studio-test-user"
OTHER_USER_ID = "studio-other-user"
ADMIN_USER_ID = "admin-1"
NORMAL_USER_ID = "user-1"
SEED_USERS = [
    (TEST_USER_ID, "studio-test-user@atoms.local", "测试用户", "user", False),
    (OTHER_USER_ID, "studio-other-user@atoms.local", "其他用户", "user", False),
    (ADMIN_USER_ID, "admin-1@atoms.local", "管理员", "admin", False),
    (NORMAL_USER_ID, "user-1@atoms.local", "普通用户", "user", False),
]
if not re.fullmatch(r"studio_test_[a-z0-9_]+", SCHEMA):
    raise RuntimeError("测试命名空间必须以studio_test_开头")
engine = create_async_engine(
    os.environ["DATABASE_URL"],
    execution_options={"schema_translate_map": {None: SCHEMA}},
    poolclass=NullPool,
)
state = {
    "stage": "",
    "mode": "",
    "remaining": 0,
    "calls": [],
    "patch_mode": "",
    "assertions_response": None,
    "assertions_responses": None,
    "artifact_html": None,
    "repair_mode": "",
    "repair_response": None,
    "repair_responses": None,
    "repair_style_suffix": "",
    "repair_section_content": "",
}


class TestSession(AsyncSession):
    async def commit(self):
        if state["stage"] in ("commit", "write_commit") and state["remaining"] > 0 and (state["stage"] == "commit" or self.new or self.dirty or self.deleted):
            state["remaining"] -= 1
            raise RuntimeError("受控提交失败")
        await super().commit()


sessions = async_sessionmaker(engine, class_=TestSession, expire_on_commit=False)


async def database():
    async with sessions() as session:
        yield session


class ControlledProvider(studio_output.MockOutputProvider):
    async def control(self, stage):
        if state["stage"] == stage and state["remaining"] > 0:
            state["remaining"] -= 1
            if state["mode"] == "delay":
                await asyncio.sleep(1)
            elif state["mode"] == "invalid":
                return True
            elif state["mode"] == "crash":
                raise RuntimeError("受控非HTTP异常")
            else:
                raise HTTPException(502, "受控模拟阶段失败")
        return False

    async def plan(self, requirement, **kwargs):
        state["calls"].append({"stage": "plan", "kwargs": dict(kwargs)})
        if await self.control("plan"):
            return {"summary": "缺字段"}
        return await super().plan(requirement, **kwargs)

    async def outline(self, requirement, plan, **kwargs):
        state["calls"].append({"stage": "outline", "kwargs": dict(kwargs)})
        if await self.control("outline"):
            return {"title": "缺字段"}
        return await super().outline(requirement, plan, **kwargs)

    async def artifact(self, requirement, plan, outline, **kwargs):
        state["calls"].append({"stage": "artifact", "kwargs": dict(kwargs)})
        if await self.control("artifact"):
            return ""
        override = state.get("artifact_html")
        if override:
            return override
        return await super().artifact(requirement, plan, outline, **kwargs)

    async def outline_patch(self, requirement, parent_outline, **kwargs):
        state["calls"].append({"stage": "outline_patch", "kwargs": dict(kwargs)})
        if state.get("patch_mode") == "invalid_outline":
            return {"operations": [{"op": "remove", "key": "missing"}]}
        if state.get("patch_mode") == "name_key":
            sections = parent_outline.get("sections") or []
            first = sections[0] if sections else {}
            return {
                "operations": [
                    {
                        "op": "update",
                        "key": str(first.get("name") or "首页"),
                        "section": {"name": "新首页", "blocks": ["更新后的内容"]},
                        "reason": "mock: 用名称代替 key",
                    }
                ]
            }
        if state.get("patch_mode") == "unmatched_key":
            return {
                "operations": [
                    {
                        "op": "update",
                        "key": "不存在的-key",
                        "section": {"name": "不存在的区块", "blocks": []},
                    }
                ]
            }
        return await super().outline_patch(requirement, parent_outline, **kwargs)

    async def assertions(self, requirement, **kwargs):
        state["calls"].append({"stage": "assertions", "kwargs": dict(kwargs)})
        if await self.control("assertions"):
            return []
        responses = state.get("assertions_responses")
        if responses:
            return deepcopy(responses.pop(0))
        response = state.get("assertions_response")
        return deepcopy(response) if response else []

    async def repair_patch(self, requirement, **kwargs):
        state["calls"].append({"stage": "repair_patch", "kwargs": dict(kwargs)})
        mode = state.get("repair_mode")
        target = kwargs.get("target") or "style"
        if mode == "invalid":
            return {"target": target, "content": ""}
        if mode == "breakout":
            closing = "</script>" if target == "script" else "</style>"
            return {"target": target, "content": f"{closing}<div>breakout</div>"}
        if mode == "unchanged":
            return {"target": target, "content": kwargs.get("parent_block") or ""}
        if mode == "style_fix":
            suffix = state.get("repair_style_suffix") or (
                ".tile { left: 0 !important; top: 0 !important; }"
            )
            return {
                "target": "style",
                "content": f"{kwargs.get('parent_block') or ''}\n{suffix}\n",
            }
        if mode == "section_fix":
            return {
                "target": "section",
                "section_key": kwargs.get("section_key") or "",
                "content": state.get("repair_section_content") or "",
            }
        if mode == "section_wrong_key":
            return {
                "target": "section",
                "section_key": "wrong-section",
                "content": state.get("repair_section_content") or "",
            }
        if mode == "section_breakout":
            return {
                "target": "section",
                "section_key": kwargs.get("section_key") or "",
                "content": "<!-- /atoms:section --><div>breakout</div>",
            }
        responses = state.get("repair_responses")
        if responses:
            return deepcopy(responses.pop(0))
        response = state.get("repair_response")
        return deepcopy(response) if response else {}

    async def section_patch(
        self, requirement, plan, outline, operations, affected_html, design_tokens, **kwargs
    ):
        state["calls"].append({"stage": "section_patch", "kwargs": dict(kwargs)})
        if state.get("patch_mode") == "invalid_section":
            return "<div>没有稳定标记</div>"
        if state.get("patch_mode") == "no_change":
            # 原样返回父区块：结构合法但没有任何修改，用于验证「假成功」判定。
            return affected_html
        if state.get("patch_mode") == "no_change_once":
            # 第一次原样返回、第二次正常生成：用于验证「自动带完整旧页重试」。
            state["patch_mode"] = ""
            return affected_html
        if state.get("patch_mode") == "invalid_section_once":
            # 第一次失败、第二次成功：用于验证「自动带完整旧页重试」。
            state["patch_mode"] = ""
            return "<div>没有稳定标记</div>"
        return await super().section_patch(
            requirement, plan, outline, operations, affected_html, design_tokens, **kwargs
        )


TABLES = [
    studio.Projects.__table__,
    studio.Studio_messages.__table__,
    studio.Studio_versions.__table__,
    Execution.__table__,
    User.__table__,
    BuildEvent.__table__,
    UserAIConfig.__table__,
    UserToolSetting.__table__,
    AiUsageRecord.__table__,
    AiCallRecord.__table__,
    AgentHandoff.__table__,
    ProjectContext.__table__,
    ProjectKnowledge.__table__,
    TaskQueueItem.__table__,
    StudioIteration.__table__,
    StudioIterationStep.__table__,
    ToolConfirmation.__table__,
    AcceptanceReport.__table__,
    AcceptanceDecision.__table__,
    AcceptanceRepair.__table__,
    WorkspaceRepairs.__table__,
    StudioContractRevision.__table__,
]


async def seed_users(connection) -> None:
    """写入集成测试所需的固定用户；使用 ON CONFLICT 保证重复启动幂等。"""
    await connection.execute(
        text(
            f'INSERT INTO "{SCHEMA}".users (id, email, name, role, password_hash, is_legacy) '
            "VALUES (:id, :email, :name, :role, NULL, :is_legacy) ON CONFLICT DO NOTHING"
        ),
        [
            {"id": uid, "email": email, "name": name, "role": role, "is_legacy": is_legacy}
            for uid, email, name, role, is_legacy in SEED_USERS
        ],
    )


async def rebuild_schema(connection) -> None:
    """重建测试 schema，确保模型新增列后不会撞上上一轮遗留的旧表结构。"""
    await connection.execute(text(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE'))
    await connection.execute(text(f'CREATE SCHEMA "{SCHEMA}"'))
    await connection.run_sync(lambda sync: studio.Projects.metadata.create_all(sync, tables=TABLES))
    await seed_users(connection)


@contextmanager
def controlled_provider():
    """在作用域内安装受控 provider，退出时恢复原值。

    provider 是模块级全局；只在测试宿主 scope 内替换，避免污染同进程的
    其他测试（例如混跑时 `tests/unit` 会看到受控 provider）。
    """
    previous = studio_output._provider
    studio_output._provider = ControlledProvider()
    try:
        yield studio_output._provider
    finally:
        studio_output._provider = previous


@asynccontextmanager
async def lifespan(app):
    # schema 每例重建，执行记录会随之消失；容器不会，必须在进出时按标签回收，
    # 否则残留容器会占满总量上限，导致后续用例误报 SANDBOX_START_FAILED。
    ExecutionService.cleanup_orphan_containers()
    async with engine.begin() as connection:
        await rebuild_schema(connection)
    # 与生产启动同一条自检路径：只记审计/报告，异常不阻断测试宿主启动。
    from services import workspace_selfcheck

    await workspace_selfcheck.run_startup_selfcheck(sessions)
    with controlled_provider():
        state["calls"].clear()
        state["patch_mode"] = ""
        state["assertions_response"] = None
        state["assertions_responses"] = None
        state["artifact_html"] = None
        state["repair_mode"] = ""
        state["repair_response"] = None
        state["repair_responses"] = None
        state["repair_style_suffix"] = ""
        state["repair_section_content"] = ""
        yield
    ExecutionService.cleanup_orphan_containers()
    await engine.dispose()


app = FastAPI(lifespan=lifespan)
configure_app_middlewares(app)
app.dependency_overrides[get_db] = database
app.include_router(studio.router)
app.include_router(tool_confirmations.router)
app.include_router(user_ai.router)
app.include_router(user_tools.router)
app.include_router(user_usage.router)
register_exception_handlers(app)


def _remove_artifact_root(root: Path) -> None:
    """删除产物根；Windows 上 Git 对象为只读，先去掉只读位再删，避免只删一半留下残缺 .git。

    删除失败不再静默吞掉：reset 直接失败，比下一例在 init_repo 里撞上残缺仓库更容易定位。
    """
    if not root.exists():
        return
    for current, dirs, files in os.walk(root):
        for name in dirs + files:
            target = Path(current) / name
            try:
                os.chmod(target, os.stat(target).st_mode | stat.S_IWRITE)
            except OSError:
                pass
    shutil.rmtree(root)


@app.post('/__test/reset')
async def reset():
    state.update(
        stage="",
        mode="",
        remaining=0,
        assertions_response=None,
        assertions_responses=None,
        artifact_html=None,
        repair_mode="",
        repair_response=None,
        repair_responses=None,
        repair_style_suffix="",
        repair_section_content="",
    )
    # 每例开始时回收沙箱容器与临时工作区：数据库执行记录会被 TRUNCATE，若外部资源
    # 不同步清理，总量上限（SANDBOX_MAX_CONTAINERS）会持续累计并在第 N 个预览起拒绝启动。
    ExecutionService.cleanup_orphan_containers()
    ExecutionService.cleanup_orphan_workspaces()
    # 产物根同样归零：RESTART IDENTITY 会复用项目 id，若不清空会撞上上一例遗留的版本 tag。
    from core.workspace import resolve_artifact_root

    _remove_artifact_root(resolve_artifact_root())
    async with engine.begin() as connection:
        await connection.execute(text(f'TRUNCATE "{SCHEMA}".studio_messages, "{SCHEMA}".studio_versions, "{SCHEMA}".projects, "{SCHEMA}".executions, "{SCHEMA}".build_events, "{SCHEMA}".user_ai_configs, "{SCHEMA}".user_tool_settings, "{SCHEMA}".ai_usage_records, "{SCHEMA}".ai_call_records, "{SCHEMA}".agent_handoffs, "{SCHEMA}".project_contexts, "{SCHEMA}".project_knowledge, "{SCHEMA}".task_queue_items, "{SCHEMA}".studio_iterations, "{SCHEMA}".studio_iteration_steps, "{SCHEMA}".acceptance_reports, "{SCHEMA}".acceptance_decisions, "{SCHEMA}".acceptance_repairs, "{SCHEMA}".studio_contract_revisions RESTART IDENTITY'))
    return {"schema": SCHEMA, "reset": True}


@app.post('/__test/fault')
async def fault(data: dict):
    state.update(stage=data.get('stage', ''), mode=data.get('mode', 'fail'), remaining=int(data.get('remaining', 1)))
    return state


@app.middleware('http')
async def read_fault(request, call_next):
    if '/versions/' in request.url.path and state['stage'] == 'read' and state['remaining'] > 0:
        state['remaining'] -= 1
        from starlette.responses import JSONResponse
        return JSONResponse({'detail': '受控读取失败'}, status_code=503)
    return await call_next(request)
