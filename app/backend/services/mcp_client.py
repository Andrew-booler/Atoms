"""Phase 6 第五块：MCP 客户端适配器（首期只读、仅 stdio）。

约定：
- ``APP_MCP_ENABLED`` 默认关闭；关闭时不启动子进程、不连接 server，也不导入官方 SDK。
- MCP server 配置只来自部署级环境变量 ``APP_MCP_SERVERS``（JSON 数组），
  由部署方维护；不支持用户填写任意 URL 或命令。首期只支持 ``transport=stdio``。
- 只暴露 ``allowed_tools`` 白名单内的工具，统一命名 ``mcp:<server>:<tool>``；
  未列入白名单的工具不生成描述符，即未知/未授权一律不暴露。
- server 返回的工具描述与 inputSchema 视为不可信数据：描述去除控制字符并截断，
  schema 只保留 ``properties``/``required``，畸形 schema 直接丢弃该工具。
- 不信任 ``readOnlyHint``：MCP 工具统一按平台只读分类（``operation=read``），
  白名单是唯一暴露依据；该 hint 只记录，不参与任何放行判断。
- 连接、初始化、``tools/list`` 失败与超时只记日志并跳过该 server，不影响主流程。
- 本批止于 ``tools/list`` 与 function schema 转换；``tools/call`` 与 function-calling
  接入在下一批，因此 MCP 工具当前不会出现在模型的工具定义里。
"""

import asyncio
import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import (
    AbstractSet,
    Any,
    Callable,
    Dict,
    List,
    Optional,
    Protocol,
    Sequence,
    Tuple,
)

from services import tool_registry

logger = logging.getLogger(__name__)

MCP_ENABLED_FLAG = "APP_MCP_ENABLED"
MCP_SERVERS_FLAG = "APP_MCP_SERVERS"

TOOL_NAME_PREFIX = "mcp"
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_TIMEOUT_SECONDS = 60.0
DEFAULT_MAX_RESULT_CHARS = 4000
MIN_MAX_RESULT_CHARS = 200
MAX_MAX_RESULT_CHARS = 20000
#: 描述来自外部 server，只保留截断后的纯文本，避免注入指令或撑爆提示词。
MAX_DESCRIPTION_CHARS = 200

_SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_TOOL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def _env_enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class MCPServerConfig:
    """一个部署级 MCP server；``allowed_tools`` 为空表示不暴露任何工具。"""

    name: str
    command: str
    args: Tuple[str, ...] = ()
    allowed_tools: Tuple[str, ...] = ()
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_result_chars: int = DEFAULT_MAX_RESULT_CHARS

    def tool_key(self, tool_name: str) -> str:
        return f"{TOOL_NAME_PREFIX}:{self.name}:{tool_name}"


@dataclass(frozen=True)
class MCPRemoteTool:
    """server 返回的原始工具描述，尚未经过白名单与 schema 校验。"""

    name: str
    description: str = ""
    input_schema: Dict[str, Any] = field(default_factory=dict)
    read_only_hint: Optional[bool] = None


@dataclass(frozen=True)
class MCPTool:
    """已通过白名单与 schema 校验的 MCP 工具描述符；不进入内置工具注册表。"""

    server: str
    name: str
    description: str
    parameters: Dict[str, Any]
    operation: str = tool_registry.TOOL_OPERATION_READ

    @property
    def key(self) -> str:
        return f"{TOOL_NAME_PREFIX}:{self.server}:{self.name}"

    def to_function_schema(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.key,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class MCPClient(Protocol):
    """MCP 客户端适配器；首期只需要列出工具。"""

    async def list_tools(self) -> Sequence[MCPRemoteTool]: ...


def is_mcp_enabled() -> bool:
    return _env_enabled(MCP_ENABLED_FLAG, False)


def parse_server_configs(raw: str) -> List[MCPServerConfig]:
    """解析部署级配置；单条非法只跳过该条，整体非法返回空列表。"""
    if not raw or not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning("%s 不是合法 JSON，已忽略全部 MCP server 配置", MCP_SERVERS_FLAG)
        return []
    if not isinstance(data, list):
        logger.warning("%s 必须是 JSON 数组，已忽略全部 MCP server 配置", MCP_SERVERS_FLAG)
        return []

    configs: List[MCPServerConfig] = []
    seen: AbstractSet[str] = set()
    for item in data:
        config = _parse_server(item)
        if config is None:
            continue
        if config.name in seen:
            logger.warning("MCP server 名称重复，已跳过：%s", config.name)
            continue
        seen = seen | {config.name}
        configs.append(config)
    return configs


def _parse_server(item: Any) -> Optional[MCPServerConfig]:
    if not isinstance(item, dict):
        logger.warning("MCP server 配置项必须是对象，已跳过")
        return None
    name = item.get("name")
    if not isinstance(name, str) or not _SERVER_NAME.match(name):
        logger.warning("MCP server 名称不合法，已跳过：%r", name)
        return None
    transport = item.get("transport", "stdio")
    if transport != "stdio":
        logger.warning("MCP server %s 的 transport=%r 暂不支持，已跳过", name, transport)
        return None
    command = item.get("command")
    if not isinstance(command, str) or not command.strip():
        logger.warning("MCP server %s 缺少可执行命令，已跳过", name)
        return None
    args = item.get("args", [])
    if not isinstance(args, list) or any(not isinstance(arg, str) for arg in args):
        logger.warning("MCP server %s 的 args 必须是字符串数组，已跳过", name)
        return None
    allowed = item.get("allowed_tools", [])
    if not isinstance(allowed, list) or any(
        not isinstance(tool, str) or not _TOOL_NAME.match(tool) for tool in allowed
    ):
        logger.warning("MCP server %s 的 allowed_tools 必须是合法工具名数组，已跳过", name)
        return None
    timeout = item.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not (0 < timeout <= MAX_TIMEOUT_SECONDS):
        logger.warning("MCP server %s 的 timeout_seconds 非法，已跳过", name)
        return None
    max_chars = item.get("max_result_chars", DEFAULT_MAX_RESULT_CHARS)
    if (
        isinstance(max_chars, bool)
        or not isinstance(max_chars, int)
        or not (MIN_MAX_RESULT_CHARS <= max_chars <= MAX_MAX_RESULT_CHARS)
    ):
        logger.warning("MCP server %s 的 max_result_chars 非法，已跳过", name)
        return None
    return MCPServerConfig(
        name=name,
        command=command.strip(),
        args=tuple(args),
        allowed_tools=tuple(allowed),
        timeout_seconds=float(timeout),
        max_result_chars=max_chars,
    )


def server_configs() -> List[MCPServerConfig]:
    """当前部署启用的 MCP server；开关关闭时返回空列表且不解析配置。"""
    if not is_mcp_enabled():
        return []
    return parse_server_configs(os.environ.get(MCP_SERVERS_FLAG, ""))


def _clean_text(value: str) -> str:
    text = _CONTROL_CHARS.sub(" ", value or "")
    text = " ".join(text.split())
    if len(text) > MAX_DESCRIPTION_CHARS:
        text = text[:MAX_DESCRIPTION_CHARS] + "…"
    return text


def _strip_titles(value: Any) -> Any:
    """去掉 schema 里的 ``title`` 展示字段，避免把外部 server 的命名噪音塞进提示词。"""
    if isinstance(value, dict):
        return {key: _strip_titles(item) for key, item in value.items() if key != "title"}
    if isinstance(value, list):
        return [_strip_titles(item) for item in value]
    return value


def _parameters(schema: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """只保留对象参数与必填列表；结构不符视为畸形 schema，返回 None。"""
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        return None
    required = schema.get("required", [])
    if not isinstance(required, list):
        return None
    return {
        "type": "object",
        "properties": _strip_titles(properties),
        "required": [name for name in required if isinstance(name, str) and name in properties],
        "additionalProperties": False,
    }


def describe_tool(config: MCPServerConfig, remote: MCPRemoteTool) -> Optional[MCPTool]:
    """白名单 + schema 校验；未授权或畸形一律返回 None，不暴露给模型。"""
    if remote.name not in config.allowed_tools:
        return None
    parameters = _parameters(remote.input_schema)
    if parameters is None:
        logger.warning("MCP 工具 %s 的参数 schema 畸形，已忽略", remote.name)
        return None
    return MCPTool(
        server=config.name,
        name=remote.name,
        description=_clean_text(remote.description),
        parameters=parameters,
    )


def _remote_tool(item: Any) -> Optional[MCPRemoteTool]:
    """把 SDK 返回对象转成内部描述；字段类型不符时丢弃该工具。"""
    name = getattr(item, "name", None)
    if not isinstance(name, str) or not _TOOL_NAME.match(name):
        logger.warning("MCP 工具名不合法，已忽略：%r", name)
        return None
    schema = getattr(item, "input_schema", None)
    if not isinstance(schema, dict):
        logger.warning("MCP 工具 %s 的 inputSchema 不是对象，已忽略", name)
        return None
    description = getattr(item, "description", None)
    annotations = getattr(item, "annotations", None)
    hint = getattr(annotations, "read_only_hint", None) if annotations is not None else None
    return MCPRemoteTool(
        name=name,
        description=description if isinstance(description, str) else "",
        input_schema=schema,
        read_only_hint=hint if isinstance(hint, bool) else None,
    )


def _default_connector(config: MCPServerConfig) -> Any:
    """懒加载官方 SDK：开关关闭时不会导入 ``mcp``，避免无谓的启动开销。"""
    from mcp import Client
    from mcp.client.stdio import StdioServerParameters

    return Client(
        StdioServerParameters(command=config.command, args=list(config.args)),
        read_timeout_seconds=config.timeout_seconds,
    )


class StdioMCPClient:
    """基于官方 SDK 的 stdio 客户端；只做 ``tools/list``。

    ``connector`` 用于测试注入假 transport（返回异步上下文管理器），
    生产默认启动真实子进程。
    """

    def __init__(
        self,
        config: MCPServerConfig,
        *,
        connector: Optional[Callable[[MCPServerConfig], Any]] = None,
    ):
        self._config = config
        self._connector = connector or _default_connector

    async def list_tools(self) -> List[MCPRemoteTool]:
        async with asyncio.timeout(self._config.timeout_seconds):
            async with self._connector(self._config) as client:
                result = await client.list_tools(cache_mode="bypass")
        items = getattr(result, "tools", None) or []
        return [tool for tool in (_remote_tool(item) for item in items) if tool is not None]


async def collect_tools(
    configs: Sequence[MCPServerConfig],
    *,
    factory: Optional[Callable[[MCPServerConfig], MCPClient]] = None,
) -> List[MCPTool]:
    """逐个 server 列工具；单个失败只记日志并继续，绝不影响主流程。"""
    build = factory or StdioMCPClient
    tools: List[MCPTool] = []
    for config in configs:
        try:
            client = build(config)
            remote_tools = await client.list_tools()
        except Exception:  # noqa: BLE001 - 连接/初始化/超时/崩溃只记日志
            logger.warning("MCP server %s 工具列表获取失败，已跳过", config.name, exc_info=True)
            continue
        for item in remote_tools:
            tool = describe_tool(config, item)
            if tool is not None:
                tools.append(tool)
    return tools


async def list_mcp_tool_definitions(
    *, factory: Optional[Callable[[MCPServerConfig], MCPClient]] = None
) -> List[Dict[str, Any]]:
    """把启用 server 的白名单工具转成 provider function schema。

    开关关闭或无有效配置时返回空列表，且不会创建任何 client。
    """
    configs = server_configs()
    if not configs:
        return []
    return [tool.to_function_schema() for tool in await collect_tools(configs, factory=factory)]
