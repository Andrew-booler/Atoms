"""多 Agent 编排器（Phase 5 ②）。

在既有 plan → outline → artifact 流水线上加一层「角色路由」与可选交接记录：

- ``APP_MULTI_AGENT_ENABLED`` 关闭（默认）时，所有调用原样直达 provider，
  不读取角色注册表、不写任何新表，与单 Agent 行为完全等价。
- 开启时，每个阶段绑定一个角色（Team Leader / Architect / Engineer），
  以 ``agent_role`` 关键字告知 provider；后续 ③ 会在同一入口写入交接记录。

之所以默认关闭：Phase 5 属增量能力，生产端当前暂停推进，默认关闭可保证
升级后响应形状、调用次数与日志完全不变，出问题只需回滚环境变量。
"""

import os
from typing import Any, Optional

from services import agent_roles
from services.agent_roles import AgentRole

MULTI_AGENT_FLAG = "APP_MULTI_AGENT_ENABLED"


def _env_enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def is_multi_agent_enabled() -> bool:
    """是否启用多 Agent 编排（默认关闭，等价于现有单 Agent 行为）。"""
    return _env_enabled(MULTI_AGENT_FLAG, False)


class AgentOrchestrator:
    """按阶段路由到 Agent 角色的薄编排层。

    ``provider`` 需实现 plan/outline/artifact 三个方法；编排器不改变它们的
    返回值形状与异常语义，只负责角色解析与（启用时的）角色参数注入。
    """

    def __init__(self, provider: Any, *, enabled: Optional[bool] = None):
        self.provider = provider
        self.enabled = is_multi_agent_enabled() if enabled is None else enabled

    def role_for_stage(self, stage: str) -> Optional[AgentRole]:
        if not self.enabled:
            return None
        return agent_roles.role_for_stage(stage)

    def _role_kwargs(self, stage: str) -> dict:
        role = self.role_for_stage(stage)
        # 关闭时返回空字典，确保调用参数与既有单 Agent 路径逐字一致。
        return {"agent_role": role.key} if role is not None else {}

    async def plan(self, requirement: str, **kwargs: Any) -> Any:
        return await self.provider.plan(requirement, **kwargs, **self._role_kwargs("plan"))

    async def outline(self, requirement: str, plan: dict, **kwargs: Any) -> Any:
        return await self.provider.outline(requirement, plan, **kwargs, **self._role_kwargs("outline"))

    async def artifact(self, requirement: str, plan: dict, outline: dict, **kwargs: Any) -> Any:
        return await self.provider.artifact(
            requirement, plan, outline, **kwargs, **self._role_kwargs("artifact")
        )
