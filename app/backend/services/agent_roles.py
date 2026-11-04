"""多 Agent 角色注册表（Phase 5 第一批角色）。

角色是「声明式」的：每个角色定义职责、可用工具集与产出契约，编排器只依赖
``stage`` 映射与 ``next_role`` 交接关系。本批只实现 Team Leader / Architect /
Engineer / Reviewer 四个核心角色；Product Manager、Data Analyst、Deep Researcher
等属于后续 Phase 5 增量，待问题卡与 @mention 能力一起落地。

未启用多 Agent（``APP_MULTI_AGENT_ENABLED`` 关闭）时，编排器完全不读取本模块
的角色映射，现有单 Agent 行为不变。
"""

from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class AgentRole:
    """一个 Agent 角色的不可变定义。"""

    key: str
    label: str
    responsibility: str
    tools: Tuple[str, ...]
    output_contract: str
    stage: Optional[str] = None
    next_role: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        return {
            "key": self.key,
            "label": self.label,
            "responsibility": self.responsibility,
            "tools": list(self.tools),
            "output_contract": self.output_contract,
            "stage": self.stage,
            "next_role": self.next_role,
        }


#: 第一批核心角色。stage 为 None 的角色不直接绑定模型生成阶段（如 Reviewer），
#: 由编排器在产物生成后调用本地校验工具。
ROLES: Tuple[AgentRole, ...] = (
    AgentRole(
        key="team_leader",
        label="Team Leader",
        responsibility="理解需求、拆解任务、生成结构化计划，并把工作交接给下一位角色。",
        tools=("project_context", "plan_validate", "handoff"),
        output_contract="PlanPayload{summary,steps,files}",
        stage="plan",
        next_role="architect",
    ),
    AgentRole(
        key="architect",
        label="Architect",
        responsibility="把计划转成页面结构、区块与交互契约，为 Engineer 提供实现蓝图。",
        tools=("project_context", "outline_validate", "handoff"),
        output_contract="OutlinePayload{title,sections,interactions}",
        stage="outline",
        next_role="engineer",
    ),
    AgentRole(
        key="engineer",
        label="Engineer",
        responsibility="按结构蓝图生成可运行的单文件产物，并保证 HTML 完整可预览。",
        tools=("artifact_generate", "artifact_validate", "handoff"),
        output_contract="ArtifactHtml{html}",
        stage="artifact",
        next_role="reviewer",
    ),
    AgentRole(
        key="reviewer",
        label="Reviewer",
        responsibility="对产物做本地结构与安全校验，输出通过/失败结论，不调用模型。",
        tools=("artifact_validate",),
        output_contract="ReviewReport{passed,reason}",
        stage=None,
        next_role=None,
    ),
)

_BY_KEY: Dict[str, AgentRole] = {role.key: role for role in ROLES}
_BY_STAGE: Dict[str, AgentRole] = {role.stage: role for role in ROLES if role.stage}


def list_roles() -> Tuple[AgentRole, ...]:
    """返回注册表中的全部核心角色（顺序即默认交接链路）。"""
    return ROLES


def get_role(key: str) -> Optional[AgentRole]:
    """按 key 查找角色；未知 key 返回 None（由调用方决定如何报错）。"""
    return _BY_KEY.get((key or "").strip().lower())


def role_for_stage(stage: str) -> Optional[AgentRole]:
    """返回绑定到生成阶段的角色；未绑定或未知阶段返回 None。"""
    return _BY_STAGE.get((stage or "").strip().lower())


def next_role(key: str) -> Optional[AgentRole]:
    """返回交接链上的下一位角色；末尾或未知角色返回 None。"""
    role = get_role(key)
    if role is None or role.next_role is None:
        return None
    return get_role(role.next_role)


def validate_registry() -> None:
    """启动期自检：key 唯一、stage 不重复、next_role 必须存在。"""
    keys = [role.key for role in ROLES]
    if len(keys) != len(set(keys)):
        raise ValueError("Agent 角色 key 重复")
    stages = [role.stage for role in ROLES if role.stage]
    if len(stages) != len(set(stages)):
        raise ValueError("Agent 角色绑定了重复的生成阶段")
    for role in ROLES:
        if role.next_role is not None and role.next_role not in _BY_KEY:
            raise ValueError(f"角色 {role.key} 的 next_role 不存在：{role.next_role}")
