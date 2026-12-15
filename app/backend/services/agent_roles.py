"""多 Agent 角色注册表（Phase 5）。

角色是「声明式」的：每个角色定义职责、可用工具集、可接管的生成阶段与
``@mention`` 别名，编排器只依赖阶段映射、``stages`` 能力与 ``next_role`` 交接关系。

本批在首批 Team Leader / Architect / Engineer / Reviewer 之上，按 roadmap 补齐
Product Manager、Data Analyst、Deep Researcher 三个角色；三者只在计划阶段作为
Team Leader 的替代角色，不改变默认交接链路。

未启用多 Agent（``APP_MULTI_AGENT_ENABLED`` 关闭）时，编排器完全不读取本模块
的角色映射，现有单 Agent 行为不变。
"""

import re
from dataclasses import dataclass
from typing import Dict, Iterable, Optional, Tuple

#: 参与生成的阶段；角色能力与阶段绑定都只能落在这里。
ALLOWED_STAGES: Tuple[str, ...] = ("plan", "outline", "artifact")

#: ``@mention`` 词元：字母/数字/下划线/连字符/中文，最多 32 字符。
#: 前导排除邮箱与网址常见字符，避免把 ``foo@bar.com`` 误判为指派。
_MENTION_PATTERN = re.compile(r"(?<![A-Za-z0-9._%+-])@([A-Za-z0-9_\u4e00-\u9fa5-]{1,32})")
_ALIAS_PATTERN = re.compile(r"^[a-z0-9_\u4e00-\u9fa5-]{1,32}$")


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
    #: 该角色可以接管的生成阶段（@mention 指派时据此路由）。
    stages: Tuple[str, ...] = ()
    #: ``@mention`` 可识别的别名（小写 ASCII 或中文），启动期校验唯一。
    aliases: Tuple[str, ...] = ()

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


@dataclass(frozen=True)
class MentionParse:
    """一次输入解析出的 ``@mention`` 结果。

    ``tokens`` 保留用户原文中的词元，``roles`` 为去重后的合法角色（按出现顺序），
    ``unknown`` 为未注册的别名，由调用方决定报错或忽略。
    """

    tokens: Tuple[str, ...]
    roles: Tuple[AgentRole, ...]
    unknown: Tuple[str, ...]

    @property
    def primary(self) -> Optional[AgentRole]:
        """首个合法角色；没有合法指派时返回 None。"""
        return self.roles[0] if self.roles else None


#: 核心角色。``stage`` 只标注默认交接链路上的绑定；``stages`` 表示角色能力。
ROLES: Tuple[AgentRole, ...] = (
    AgentRole(
        key="team_leader",
        label="Team Leader",
        responsibility="理解需求、拆解任务、生成结构化计划，并把工作交接给下一位角色。",
        tools=("project_context", "plan_validate", "handoff"),
        output_contract="PlanPayload{summary,steps,files}",
        stage="plan",
        next_role="architect",
        stages=("plan",),
        aliases=("team_leader", "teamleader", "leader", "tl", "队长", "组长"),
    ),
    AgentRole(
        key="architect",
        label="Architect",
        responsibility="把计划转成页面结构、区块与交互契约，为 Engineer 提供实现蓝图。",
        tools=("project_context", "outline_validate", "handoff"),
        output_contract="OutlinePayload{title,sections,interactions}",
        stage="outline",
        next_role="engineer",
        stages=("outline",),
        aliases=("architect", "架构师", "架构"),
    ),
    AgentRole(
        key="engineer",
        label="Engineer",
        responsibility="按结构蓝图生成可运行的单文件产物，并保证 HTML 完整可预览。",
        tools=("artifact_generate", "artifact_validate", "handoff"),
        output_contract="ArtifactHtml{html}",
        stage="artifact",
        next_role="reviewer",
        stages=("artifact",),
        aliases=("engineer", "工程师", "开发"),
    ),
    AgentRole(
        key="reviewer",
        label="Reviewer",
        responsibility="对产物做本地结构与安全校验，输出通过/失败结论，不调用模型。",
        tools=("artifact_validate",),
        output_contract="ReviewReport{passed,reason}",
        stage=None,
        next_role=None,
        stages=(),
        aliases=("reviewer", "review", "评审", "审核"),
    ),
    AgentRole(
        key="product_manager",
        label="Product Manager",
        responsibility="澄清需求边界、目标用户与优先级，把原始诉求收敛成可执行的范围。",
        tools=("project_context", "plan_validate", "handoff"),
        output_contract="PlanPayload{summary,steps,files}",
        stage=None,
        next_role=None,
        stages=("plan",),
        aliases=("product_manager", "productmanager", "pm", "产品经理", "产品"),
    ),
    AgentRole(
        key="data_analyst",
        label="Data Analyst",
        responsibility="梳理数据来源、指标口径与统计呈现方式，为页面提供数据视角。",
        tools=("project_context", "plan_validate", "handoff"),
        output_contract="PlanPayload{summary,steps,files}",
        stage=None,
        next_role=None,
        stages=("plan",),
        aliases=("data_analyst", "dataanalyst", "analyst", "da", "数据分析师", "数据分析"),
    ),
    AgentRole(
        key="deep_researcher",
        label="Deep Researcher",
        responsibility="收集市场、竞品与技术资料，把调研结论整理成需求可用的依据。",
        tools=("project_context", "plan_validate", "handoff"),
        output_contract="PlanPayload{summary,steps,files}",
        stage=None,
        next_role=None,
        stages=("plan",),
        aliases=("deep_researcher", "deepresearcher", "researcher", "调研员", "研究员", "调研"),
    ),
)

_BY_KEY: Dict[str, AgentRole] = {role.key: role for role in ROLES}
_BY_STAGE: Dict[str, AgentRole] = {role.stage: role for role in ROLES if role.stage}
_BY_ALIAS: Dict[str, AgentRole] = {
    alias: role for role in ROLES for alias in role.aliases
}


def list_roles() -> Tuple[AgentRole, ...]:
    """返回注册表中的全部角色（前四个顺序即默认交接链路）。"""
    return ROLES


def get_role(key: str) -> Optional[AgentRole]:
    """按 key 查找角色；未知 key 返回 None（由调用方决定如何报错）。"""
    return _BY_KEY.get((key or "").strip().lower())


def role_for_stage(stage: str) -> Optional[AgentRole]:
    """返回默认绑定到生成阶段的角色；未绑定或未知阶段返回 None。"""
    return _BY_STAGE.get((stage or "").strip().lower())


def next_role(key: str) -> Optional[AgentRole]:
    """返回交接链上的下一位角色；末尾或未知角色返回 None。"""
    role = get_role(key)
    if role is None or role.next_role is None:
        return None
    return get_role(role.next_role)


def resolve_mention_token(token: str) -> Optional[AgentRole]:
    """把 ``@`` 后的词元解析为角色；大小写不敏感，未注册返回 None。"""
    return _BY_ALIAS.get((token or "").strip().lower())


def parse_mentions(text: str) -> MentionParse:
    """解析输入中的 ``@角色`` 指派，纯函数、不做 I/O。

    未注册别名不在此处抛错，交由编排器统一映射为业务异常；同一角色重复
    出现只保留一次，``primary`` 为首个合法角色。
    """
    tokens: list[str] = []
    roles: list[AgentRole] = []
    unknown: list[str] = []
    seen: set[str] = set()
    for match in _MENTION_PATTERN.finditer(text or ""):
        token = match.group(1)
        role = resolve_mention_token(token)
        if role is None:
            if token not in unknown:
                unknown.append(token)
            continue
        tokens.append(token)
        if role.key not in seen:
            seen.add(role.key)
            roles.append(role)
    return MentionParse(tokens=tuple(tokens), roles=tuple(roles), unknown=tuple(unknown))


def _aliases_of(roles: Iterable[AgentRole]) -> list[str]:
    return [alias for role in roles for alias in role.aliases]


def validate_registry() -> None:
    """启动期自检：key/别名唯一、stage 与能力合法、next_role 必须存在。"""
    keys = [role.key for role in ROLES]
    if len(keys) != len(set(keys)):
        raise ValueError("Agent 角色 key 重复")
    stages = [role.stage for role in ROLES if role.stage]
    if len(stages) != len(set(stages)):
        raise ValueError("Agent 角色绑定了重复的生成阶段")
    aliases = _aliases_of(ROLES)
    if len(aliases) != len(set(aliases)):
        raise ValueError("Agent 角色别名重复")
    for role in ROLES:
        for stage in role.stages:
            if stage not in ALLOWED_STAGES:
                raise ValueError(f"角色 {role.key} 声明了未知生成阶段：{stage}")
        for alias in role.aliases:
            if alias != alias.lower() or not _ALIAS_PATTERN.match(alias):
                raise ValueError(f"角色 {role.key} 的别名不合法：{alias}")
        if role.next_role is not None and role.next_role not in _BY_KEY:
            raise ValueError(f"角色 {role.key} 的 next_role 不存在：{role.next_role}")
