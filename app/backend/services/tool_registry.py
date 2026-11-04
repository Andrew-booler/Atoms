"""Phase 6：内置工具注册表。

第一阶段只承载来源为 ``builtin`` 的工具；MCP 与外部连接器在后续增量接入时，
沿用同一份 ``ToolSpec`` 元数据（名称、说明、权限、是否项目隔离、输入模型、超时）。
注册表本身无副作用，执行入口见 ``services/tool_executor.py``。
"""
import inspect
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Type

from pydantic import BaseModel, ConfigDict

TOOL_SOURCE_BUILTIN = "builtin"
TOOL_SOURCE_MCP = "mcp"
TOOL_SOURCE_CONNECTOR = "connector"

#: 工具副作用分类：读类可直接执行，写类必须显式确认且不得在生成过程中静默执行。
TOOL_OPERATION_READ = "read"
TOOL_OPERATION_WRITE = "write"
_OPERATIONS = (TOOL_OPERATION_READ, TOOL_OPERATION_WRITE)

#: 来源排序仅用于稳定展示顺序。
_SOURCE_ORDER = (TOOL_SOURCE_BUILTIN, TOOL_SOURCE_MCP, TOOL_SOURCE_CONNECTOR)


class ToolInput(BaseModel):
    """工具输入基类：未知字段直接拒绝，避免调用方误传被静默忽略。"""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class ToolSpec:
    """一个可被 Agent 发现的工具。handler 必须为 async 且返回 dict。"""

    name: str
    description: str
    source: str
    permission: str
    project_scoped: bool
    input_model: Type[BaseModel]
    handler: Callable[..., Awaitable[Dict[str, Any]]]
    operation: str = TOOL_OPERATION_READ
    timeout_seconds: float = 5.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "source": self.source,
            "permission": self.permission,
            "project_scoped": self.project_scoped,
            "operation": self.operation,
        }


_TOOLS: Dict[str, ToolSpec] = {}


def register_tool(spec: ToolSpec) -> None:
    if not spec.name or not spec.name.replace("_", "").isalnum():
        raise ValueError(f"工具名称不合法：{spec.name!r}")
    if spec.name in _TOOLS:
        raise ValueError(f"工具已注册：{spec.name}")
    if spec.source not in _SOURCE_ORDER:
        raise ValueError(f"未知工具来源：{spec.source}")
    if spec.operation not in _OPERATIONS:
        raise ValueError(f"未知工具类型：{spec.operation}")
    if not inspect.iscoroutinefunction(spec.handler):
        raise ValueError(f"工具 handler 必须为 async：{spec.name}")
    _TOOLS[spec.name] = spec


def unregister_tool(name: str) -> None:
    """仅供测试隔离使用；生产工具随进程常驻。"""
    _TOOLS.pop(name, None)


def get_tool(name: str) -> Optional[ToolSpec]:
    return _TOOLS.get(name)


def list_tools(source: Optional[str] = None) -> List[ToolSpec]:
    specs = [spec for spec in _TOOLS.values() if source is None or spec.source == source]
    return sorted(specs, key=lambda spec: (_SOURCE_ORDER.index(spec.source), spec.name))


def validate_registry() -> List[str]:
    """返回注册表问题列表；空列表表示健康。"""
    problems: List[str] = []
    for name, spec in _TOOLS.items():
        if name != spec.name:
            problems.append(f"键名与工具名不一致：{name} != {spec.name}")
        if spec.timeout_seconds <= 0:
            problems.append(f"{name} 的超时必须为正数")
        if not spec.permission:
            problems.append(f"{name} 缺少权限声明")
        if spec.operation not in _OPERATIONS:
            problems.append(f"{name} 的工具类型不合法：{spec.operation}")
    return problems
