"""Phase 5：按角色的提示词注入（只影响真实模型路径）。

编排器在 ``APP_MULTI_AGENT_ENABLED`` 打开时把 ``agent_role`` 传给 provider；
provider 据此为当前阶段追加一段角色指令，让 ``@mention`` 指派真正改变模型行为，
而不只是改终端标签与交接记录。

开关关闭时编排器不传 ``agent_role``，provider 不追加任何文本，系统提示词与
旧版逐字一致。
"""
from typing import Dict, Optional

#: 角色 key -> 阶段 -> 角色指令；只覆盖该角色声明的生成阶段。
ROLE_INSTRUCTIONS: Dict[str, Dict[str, str]] = {
    "team_leader": {
        "plan": (
            "你是 Team Leader：先把需求拆成可由团队协作交付的计划，明确目标用户、"
            "范围边界与验收标准，再给出 3-5 个真正可执行的实现步骤。"
        ),
    },
    "product_manager": {
        "plan": (
            "你是 Product Manager：优先澄清目标用户、使用场景与首版范围，"
            "步骤要体现需求边界与优先级取舍，不要堆技术细节。"
        ),
    },
    "data_analyst": {
        "plan": (
            "你是 Data Analyst：明确数据来源、指标口径与统计呈现方式，"
            "步骤要包含示例数据与可展示的统计视图。"
        ),
    },
    "deep_researcher": {
        "plan": (
            "你是 Deep Researcher：先给出市场、竞品或技术依据的结论，"
            "再把调研结论落成可验证的实现步骤。"
        ),
    },
    "architect": {
        "outline": (
            "你是 Architect：把计划转成清晰的页面结构、区块职责、交互契约与示例数据，"
            "让 Engineer 无需再猜即可直接实现。"
        ),
    },
    "engineer": {
        "artifact": (
            "你是 Engineer：严格按 Outline 的区块、交互与示例数据实现可运行的单文件 HTML，"
            "优先保证交互真实可用、区块标记稳定。"
        ),
    },
}


def instruction_for(role_key: Optional[str], stage: str) -> str:
    """返回角色在指定阶段的指令；未注册或该阶段不支持时返回空串。"""
    if not role_key:
        return ""
    return ROLE_INSTRUCTIONS.get(str(role_key).strip().lower(), {}).get(stage, "")
