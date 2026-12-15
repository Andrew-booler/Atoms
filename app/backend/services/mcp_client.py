"""Phase 6 MCP 客户端适配器（只读、仅 stdio）。

约定：
- ``APP_MCP_ENABLED`` 默认关闭；关闭时不启动子进程、不连接 server，也不导入官方 SDK。
- MCP server 配置只来自部署级环境变量 ``APP_MCP_SERVERS``（JSON 数组），
  由部署方维护；不支持用户填写任意 URL 或命令。首期只支持 ``transport=stdio``。
- 只暴露 ``allowed_tools`` 白名单内的工具；内部键名 ``mcp:<server>:<tool>`` 含冒号，
  不能直接当 provider 的 function name，因此再派生稳定别名 ``mcp__server__tool``
  （冲突或超长时加确定性后缀），模型只能通过别名调用。
- server 返回的工具描述、inputSchema 与调用结果都视为不可信数据：描述去除控制字符
  并截断，schema 只保留 ``properties``/``required``，畸形 schema 直接丢弃该工具；
  结果只取 text content，按 ``max_result_chars`` 截断，错误只映射为固定错误码。
- 不信任 ``readOnlyHint``：MCP 工具统一按平台只读分类（``operation=read``），
  白名单是唯一暴露依据；该 hint 只记录，不参与任何放行判断。
- 连接、初始化、``tools/list``、``tools/call`` 失败与超时只记日志：
  列工具时跳过该 server，调用时抛 ``MCPCallError``（固定错误码）由上层转错误结果。
- 生产启用前需要为 MCP server 增加容器隔离与出站网络限制：当前由后端进程直接拉起
  stdio 子进程，子进程与后端同权限。
"""

import asyncio
import hashlib
import json
import logging
import os
import re
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field, replace
from typing import (
    AbstractSet,
    Any,
    Callable,
    Dict,
    FrozenSet,
    List,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    Tuple,
)

from core import error_codes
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

#: provider function name 的通用约束：``[A-Za-z0-9_-]``，最长 64。
MAX_ALIAS_LEN = 64
ALIAS_HASH_LEN = 8
_CONFLICT_HASH_LEN = 6

MCP_ALLOW_UNSANDBOXED_FLAG = "APP_MCP_ALLOW_UNSANDBOXED"
#: 写工具总开关：默认关闭，关闭时写工具完全不进入模型 schema。
WRITE_TOOLS_FLAG = "APP_WRITE_TOOLS_ENABLED"
MCP_MOUNT_ROOTS_FLAG = "APP_MCP_MOUNT_ROOTS"

SANDBOX_DOCKER = "docker"
SANDBOX_HOST = "host"
_SANDBOX_MODES = (SANDBOX_DOCKER, SANDBOX_HOST)
DEFAULT_SANDBOX_MEMORY = "512m"
DEFAULT_SANDBOX_CPUS = 1.0
DEFAULT_SANDBOX_PIDS = 128
DEFAULT_SANDBOX_USER = "65534:65534"
MAX_SANDBOX_CPUS = 64.0
MAX_SANDBOX_PIDS = 100000
#: 容器内挂载点必须是绝对 POSIX 路径；宿主路径必须落在允许根目录下。
_DOCKER_SOCKET = "docker.sock"

_SERVER_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_TOOL_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_ALIAS_INVALID = re.compile(r"[^A-Za-z0-9_-]")
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
#: 镜像名只允许仓库/标签/摘要字符，禁止空格、分号、$、引号与以 ``-`` 开头（防止参数注入）。
_IMAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,254}$")
_MEMORY = re.compile(r"^[1-9][0-9]{0,5}[bkmgBKMG]?$")
_USER = re.compile(r"^[a-z_][a-z0-9_-]{0,31}(:[a-z_][a-z0-9_-]{0,31})?$")
_UID_GID = re.compile(r"^[0-9]{1,7}:[0-9]{1,7}$")


def _env_enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class MCPServerConfig:
    """一个部署级 MCP server；``allowed_tools`` 为空表示不暴露任何工具。

    默认在 Docker 沙箱内运行（``sandbox_mode=docker``，需要 ``image``）；
    ``sandbox_mode=host`` 直接在本机起子进程，必须显式 ``APP_MCP_ALLOW_UNSANDBOXED=true``。
    """

    name: str
    command: str
    args: Tuple[str, ...] = ()
    allowed_tools: Tuple[str, ...] = ()
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    max_result_chars: int = DEFAULT_MAX_RESULT_CHARS
    #: 写工具白名单：只有同时出现在 ``allowed_tools`` 与 ``write_tools`` 的才是写工具。
    write_tools: Tuple[str, ...] = ()
    sandbox_mode: str = SANDBOX_DOCKER
    image: str = ""
    network: str = "none"
    #: (宿主路径, 容器内路径)，全部只读。
    mounts: Tuple[Tuple[str, str], ...] = ()
    memory: str = DEFAULT_SANDBOX_MEMORY
    cpus: float = DEFAULT_SANDBOX_CPUS
    pids_limit: int = DEFAULT_SANDBOX_PIDS
    user: str = DEFAULT_SANDBOX_USER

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
    #: provider 安全别名，由 ``build_catalog`` 分配；空串表示尚未分配。
    alias: str = ""

    @property
    def key(self) -> str:
        return f"{TOOL_NAME_PREFIX}:{self.server}:{self.name}"

    def to_function_schema(self) -> Dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.alias or self.key,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class MCPCallError(Exception):
    """一次 MCP 工具调用的失败；只带固定错误码与用户可读文案，不透出内部细节。"""

    def __init__(self, code: str):
        message = error_codes.ERROR_MESSAGES.get(code, error_codes.ERROR_MESSAGES[error_codes.TOOL_EXECUTION_FAILED])
        super().__init__(message)
        self.code = code
        self.message = message


class MCPClient(Protocol):
    """MCP 客户端适配器：列出白名单工具、执行调用，并在请求结束时关闭连接。"""

    async def list_tools(self) -> Sequence[MCPRemoteTool]: ...

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]: ...

    async def aclose(self) -> None: ...


def is_mcp_enabled() -> bool:
    return _env_enabled(MCP_ENABLED_FLAG, False)


def is_write_tools_enabled() -> bool:
    """写工具总开关：关闭时写工具不进入 schema、也不可被模型触发确认。"""
    return _env_enabled(WRITE_TOOLS_FLAG, False)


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
    write = item.get("write_tools", [])
    if not isinstance(write, list) or any(not isinstance(tool, str) or not _TOOL_NAME.match(tool) for tool in write):
        logger.warning("MCP server %s 的 write_tools 必须是合法工具名数组，已跳过", name)
        return None
    dropped = [tool for tool in write if tool not in allowed]
    if dropped:
        logger.warning("MCP server %s 的 write_tools 未包含在 allowed_tools 中，已忽略：%s", name, dropped)
    write_tools = tuple(dict.fromkeys(tool for tool in write if tool in allowed))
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
    sandbox = _parse_sandbox(name, item)
    if sandbox is None:
        return None
    return MCPServerConfig(
        name=name,
        command=command.strip(),
        args=tuple(args),
        allowed_tools=tuple(allowed),
        timeout_seconds=float(timeout),
        max_result_chars=max_chars,
        write_tools=write_tools,
        **sandbox,
    )


def _normalize_host_path(value: str) -> str:
    """统一宿主路径：绝对化、解析符号链接、Windows 下统一盘符大小写与分隔符。"""
    return os.path.normcase(os.path.realpath(os.path.abspath(value)))


def _mount_roots() -> Tuple[str, ...]:
    """允许挂载的宿主根目录（``APP_MCP_MOUNT_ROOTS``，``os.pathsep`` 分隔）。"""
    raw = os.environ.get(MCP_MOUNT_ROOTS_FLAG, "")
    roots: List[str] = []
    for part in raw.replace(";", os.pathsep).split(os.pathsep):
        candidate = part.strip().strip('"').strip("'")
        if candidate:
            roots.append(_normalize_host_path(candidate))
    return tuple(roots)


def _within_roots(path: str, roots: Tuple[str, ...]) -> bool:
    for root in roots:
        try:
            if os.path.commonpath([root, path]) == root:
                return True
        except ValueError:  # 不同盘符等无法比较的情况
            continue
    return False


def _parse_mounts(name: str, raw: Any) -> Optional[Tuple[Tuple[str, str], ...]]:
    """校验只读挂载：宿主路径必须在允许根目录内，容器路径必须是绝对 POSIX 路径。"""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        logger.warning("MCP server %s 的 sandbox.mounts 必须是数组，已跳过", name)
        return None
    roots = _mount_roots()
    mounts: List[Tuple[str, str]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            logger.warning("MCP server %s 的挂载项必须是对象，已跳过", name)
            return None
        source = entry.get("source")
        target = entry.get("target")
        if not isinstance(source, str) or not source.strip():
            logger.warning("MCP server %s 的挂载缺少 source，已跳过", name)
            return None
        if not isinstance(target, str) or not target.startswith("/"):
            logger.warning("MCP server %s 的挂载 target 必须是绝对容器路径，已跳过", name)
            return None
        if ".." in target.split("/"):
            logger.warning("MCP server %s 的挂载 target 不允许包含 ..，已跳过", name)
            return None
        normalized = _normalize_host_path(source)
        if _DOCKER_SOCKET in normalized:
            logger.warning("MCP server %s 试图挂载 Docker socket，已跳过", name)
            return None
        if not roots or not _within_roots(normalized, roots):
            logger.warning("MCP server %s 的挂载不在允许根目录内，已跳过：%s", name, source)
            return None
        mounts.append((normalized, target))
    return tuple(dict.fromkeys(mounts))


def _parse_sandbox(name: str, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """解析并校验 sandbox 配置；任何非法项都整条拒绝，不做静默降级。"""
    raw = item.get("sandbox", {})
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        logger.warning("MCP server %s 的 sandbox 必须是对象，已跳过", name)
        return None
    mode = raw.get("mode", SANDBOX_DOCKER)
    if mode not in _SANDBOX_MODES:
        logger.warning("MCP server %s 的 sandbox.mode=%r 不支持，已跳过", name, mode)
        return None
    if mode == SANDBOX_HOST and not _env_enabled(MCP_ALLOW_UNSANDBOXED_FLAG, False):
        logger.warning("MCP server %s 请求 host 模式但未开启 %s，已跳过", name, MCP_ALLOW_UNSANDBOXED_FLAG)
        return None
    network = raw.get("network", "none")
    if network != "none":
        logger.warning("MCP server %s 的 sandbox.network=%r 暂不支持，已跳过", name, network)
        return None
    memory = raw.get("memory", DEFAULT_SANDBOX_MEMORY)
    if not isinstance(memory, str) or not _MEMORY.match(memory):
        logger.warning("MCP server %s 的 sandbox.memory 非法，已跳过", name)
        return None
    cpus = raw.get("cpus", DEFAULT_SANDBOX_CPUS)
    if isinstance(cpus, bool) or not isinstance(cpus, (int, float)) or not (0 < float(cpus) <= MAX_SANDBOX_CPUS):
        logger.warning("MCP server %s 的 sandbox.cpus 非法，已跳过", name)
        return None
    pids = raw.get("pids_limit", DEFAULT_SANDBOX_PIDS)
    if isinstance(pids, bool) or not isinstance(pids, int) or not (0 < pids <= MAX_SANDBOX_PIDS):
        logger.warning("MCP server %s 的 sandbox.pids_limit 非法，已跳过", name)
        return None
    user = raw.get("user", DEFAULT_SANDBOX_USER)
    if not isinstance(user, str) or not (_UID_GID.match(user) or _USER.match(user)):
        logger.warning("MCP server %s 的 sandbox.user 非法，已跳过", name)
        return None
    mounts = _parse_mounts(name, raw.get("mounts"))
    if mounts is None:
        return None
    image = ""
    if mode == SANDBOX_DOCKER:
        image = raw.get("image")
        if not isinstance(image, str) or not _IMAGE_NAME.match(image):
            logger.warning("MCP server %s 的 sandbox.image 缺失或非法，已跳过", name)
            return None
    return {
        "sandbox_mode": mode,
        "image": image,
        "network": network,
        "mounts": mounts,
        "memory": memory,
        "cpus": float(cpus),
        "pids_limit": pids,
        "user": user,
    }


def launch_command(config: MCPServerConfig) -> Tuple[str, List[str]]:
    """生成实际启动命令：docker 模式由容器隔离，host 模式直接执行。

    Docker 参数固定为一次性、无网络、只读根文件系统、丢弃全部 capability、
    禁止提权；不挂 Docker socket，也不注入宿主环境变量。
    """
    if config.sandbox_mode == SANDBOX_HOST:
        return config.command, list(config.args)
    args = [
        "run",
        "--rm",
        "-i",
        "--network",
        "none",
        "--read-only",
        "--tmpfs",
        "/tmp",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--memory",
        config.memory,
        "--cpus",
        f"{config.cpus:g}",
        "--pids-limit",
        str(config.pids_limit),
        "--user",
        config.user,
    ]
    for source, target in config.mounts:
        args += ["--mount", f"type=bind,source={source},target={target},readonly"]
    args += [config.image, config.command, *config.args]
    return "docker", args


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
        # 只按部署级 write_tools 白名单判定读写，不信任 server 自报的 readOnlyHint。
        operation=(
            tool_registry.TOOL_OPERATION_WRITE
            if remote.name in config.write_tools
            else tool_registry.TOOL_OPERATION_READ
        ),
    )


def provider_alias(server: str, name: str) -> str:
    """把 ``mcp:<server>:<tool>`` 派生为 provider 安全别名 ``mcp__<server>__<tool>``。

    非法字符统一替换为 ``_``；超过 64 字符时截断并附确定性哈希后缀，
    保证同名输入永远得到同一个别名。
    """
    base = f"mcp__{_ALIAS_INVALID.sub('_', server)}__{_ALIAS_INVALID.sub('_', name)}"
    if len(base) <= MAX_ALIAS_LEN:
        return base
    suffix = hashlib.sha256(f"{server}:{name}".encode("utf-8")).hexdigest()[:ALIAS_HASH_LEN]
    return f"{base[: MAX_ALIAS_LEN - ALIAS_HASH_LEN - 1]}_{suffix}"


def _conflict_alias(alias: str, key: str) -> str:
    """别名撞车时加确定性后缀；仍超长则截断，结果仍在同一命名空间内。"""
    suffix = hashlib.sha256(key.encode("utf-8")).hexdigest()[:_CONFLICT_HASH_LEN]
    truncated = alias[: MAX_ALIAS_LEN - _CONFLICT_HASH_LEN - 1]
    return f"{truncated}_{suffix}"


@dataclass(frozen=True)
class MCPToolCatalog:
    """一次请求内的 MCP 工具目录：别名 → 工具，按 server 保留调用配置。"""

    tools: Tuple[MCPTool, ...] = ()
    configs: Mapping[str, MCPServerConfig] = field(default_factory=dict)
    #: 每个 server 一个长连接 client：单请求内 tools/list 与多次 tools/call 复用。
    clients: Mapping[str, "MCPClient"] = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.tools)

    @property
    def aliases(self) -> FrozenSet[str]:
        return frozenset(tool.alias for tool in self.tools)

    def get(self, alias: str) -> Optional[MCPTool]:
        for tool in self.tools:
            if tool.alias == alias:
                return tool
        return None

    def definitions(self, *, include_write: bool = True) -> List[Dict[str, Any]]:
        """function schema；``include_write=False`` 时剔除写工具（默认关闭场景）。"""
        return [
            tool.to_function_schema()
            for tool in self.tools
            if include_write or tool.operation != tool_registry.TOOL_OPERATION_WRITE
        ]

    def excluding(self, blocked: AbstractSet[str]) -> "MCPToolCatalog":
        """剔除被部署级或用户级禁用的别名；未命中时原样返回。"""
        if not blocked:
            return self
        tools = tuple(tool for tool in self.tools if tool.alias not in blocked)
        if len(tools) == len(self.tools):
            return self
        servers = {tool.server for tool in tools}
        return MCPToolCatalog(
            tools=tools,
            configs={name: cfg for name, cfg in self.configs.items() if name in servers},
            # 保留全部连接：即使工具被禁用，也要在请求结束时统一关闭。
            clients=self.clients,
        )

    async def aclose(self) -> None:
        """关闭全部 server 连接；幂等，单个关闭失败不影响其余连接。"""
        for name, client in list(self.clients.items()):
            try:
                await client.aclose()
            except Exception:  # noqa: BLE001 - 清理失败只记日志
                logger.warning("关闭 MCP server %s 连接失败", name, exc_info=True)

    async def call(
        self,
        alias: str,
        arguments: Dict[str, Any],
        *,
        factory: Optional[Callable[[MCPServerConfig], MCPClient]] = None,
    ) -> Dict[str, Any]:
        """按别名调用一次工具；优先复用目录内连接，未授权/未知别名转固定错误码。"""
        tool = self.get(alias)
        if tool is None:
            raise MCPCallError(error_codes.TOOL_NOT_FOUND)
        config = self.configs.get(tool.server)
        if config is None:
            raise MCPCallError(error_codes.TOOL_SOURCE_UNAVAILABLE)
        client = self.clients.get(tool.server)
        if client is None:
            if factory is None:
                raise MCPCallError(error_codes.TOOL_SOURCE_UNAVAILABLE)
            client = factory(config)
        return await client.call_tool(tool.name, arguments)


def build_catalog(
    tools: Sequence[MCPTool],
    configs: Sequence[MCPServerConfig],
    *,
    clients: Optional[Mapping[str, "MCPClient"]] = None,
) -> MCPToolCatalog:
    """为工具分配稳定别名并绑定 server 配置/连接；别名二次冲突的工具直接丢弃。"""
    by_server = {config.name: config for config in configs}
    used: Dict[str, str] = {}
    entries: List[MCPTool] = []
    for tool in tools:
        alias = provider_alias(tool.server, tool.name)
        if alias in used and used[alias] != tool.key:
            alias = _conflict_alias(alias, tool.key)
        if alias in used:
            logger.warning("MCP 工具别名冲突且无法消解，已忽略：%s（%s）", tool.key, alias)
            continue
        used[alias] = tool.key
        entries.append(replace(tool, alias=alias))
    servers = {tool.server for tool in entries}
    return MCPToolCatalog(
        tools=tuple(entries),
        configs={name: cfg for name, cfg in by_server.items() if name in servers},
        clients=dict(clients or {}),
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

    command, args = launch_command(config)
    return Client(
        StdioServerParameters(command=command, args=args),
        read_timeout_seconds=config.timeout_seconds,
    )


class StdioMCPClient:
    """基于官方 SDK 的 stdio 客户端：``tools/list`` 与 ``tools/call``。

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
        #: 单请求内复用：首次使用时建立连接，`aclose()` 或连接异常时重建。
        self._client: Any = None
        self._stack: Optional[AsyncExitStack] = None

    async def _connection(self) -> Any:
        if self._client is None:
            stack = AsyncExitStack()
            client = await stack.enter_async_context(self._connector(self._config))
            self._stack = stack
            self._client = client
        return self._client

    async def aclose(self) -> None:
        """关闭连接（幂等）；清理失败只记日志，不向调用方抛错。"""
        stack, self._stack = self._stack, None
        self._client = None
        if stack is None:
            return
        with suppress(Exception):
            await stack.aclose()

    async def list_tools(self) -> List[MCPRemoteTool]:
        try:
            async with asyncio.timeout(self._config.timeout_seconds):
                client = await self._connection()
                result = await client.list_tools(cache_mode="bypass")
        except Exception:
            # 连接可能已损坏：关闭后由下一次调用重建，避免半开连接被复用。
            await self.aclose()
            raise
        items = getattr(result, "tools", None) or []
        return [tool for tool in (_remote_tool(item) for item in items) if tool is not None]

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """执行一次只读工具调用；超时/崩溃/协议异常统一映射为固定错误码。"""
        if not isinstance(arguments, dict):
            raise MCPCallError(error_codes.TOOL_INPUT_INVALID)
        if not isinstance(name, str) or not name.strip():
            raise MCPCallError(error_codes.TOOL_NOT_FOUND)
        try:
            async with asyncio.timeout(self._config.timeout_seconds):
                client = await self._connection()
                result = await client.call_tool(name, arguments)
        except MCPCallError:
            raise
        except TimeoutError as exc:
            await self.aclose()
            logger.warning("MCP server %s 调用工具 %s 超时", self._config.name, name)
            raise MCPCallError(error_codes.TOOL_TIMEOUT) from exc
        except Exception as exc:  # noqa: BLE001 - 连接/协议/子进程崩溃统一按来源不可用
            await self.aclose()
            logger.warning("MCP server %s 调用工具 %s 失败", self._config.name, name, exc_info=True)
            raise MCPCallError(error_codes.TOOL_SOURCE_UNAVAILABLE) from exc
        return self._render_result(name, result)

    def _render_result(self, name: str, result: Any) -> Dict[str, Any]:
        """只取 text content；服务端报错与无文本结果都按执行失败处理。"""
        if getattr(result, "is_error", False):
            raise MCPCallError(error_codes.TOOL_EXECUTION_FAILED)
        items = getattr(result, "content", None)
        texts: List[str] = []
        if isinstance(items, (list, tuple)):
            for item in items:
                if getattr(item, "type", None) != "text":
                    continue
                text = getattr(item, "text", None)
                if isinstance(text, str):
                    texts.append(text)
        if not texts:
            raise MCPCallError(error_codes.TOOL_EXECUTION_FAILED)
        text = "\n".join(texts)
        limit = self._config.max_result_chars
        truncated = len(text) > limit
        if truncated:
            text = text[:limit] + "…"
        return {
            "server": self._config.name,
            "tool": name,
            "text": text,
            "truncated": truncated,
            "content_items": len(texts),
        }


async def collect_tools(
    configs: Sequence[MCPServerConfig],
    *,
    factory: Optional[Callable[[MCPServerConfig], MCPClient]] = None,
    clients: Optional[Mapping[str, MCPClient]] = None,
) -> List[MCPTool]:
    """逐个 server 列工具；单个失败只记日志并继续，绝不影响主流程。

    ``clients`` 由调用方持有（请求级复用），此时不在本函数关闭；
    否则临时创建的 client 在列完工具后立即关闭，避免泄漏子进程。
    """
    build = factory or StdioMCPClient
    tools: List[MCPTool] = []
    for config in configs:
        client = clients.get(config.name) if clients else None
        owned = client is None
        if client is None:
            client = build(config)
        try:
            remote_tools = await client.list_tools()
        except Exception:  # noqa: BLE001 - 连接/初始化/超时/崩溃只记日志
            logger.warning("MCP server %s 工具列表获取失败，已跳过", config.name, exc_info=True)
            if owned:
                await _close_quietly(client)
            continue
        for item in remote_tools:
            tool = describe_tool(config, item)
            if tool is not None:
                tools.append(tool)
        if owned:
            await _close_quietly(client)
    return tools


async def _close_quietly(client: MCPClient) -> None:
    with suppress(Exception):
        await client.aclose()


async def load_catalog(*, factory: Optional[Callable[[MCPServerConfig], MCPClient]] = None) -> MCPToolCatalog:
    """加载当前部署的 MCP 工具目录；开关关闭或配置为空时不创建任何 client。

    每个 server 只创建一个 client，``tools/list`` 与后续多次 ``tools/call`` 复用；
    调用方必须在请求结束时 ``aclose()`` 目录。
    """
    configs = server_configs()
    if not configs:
        return MCPToolCatalog()
    build = factory or StdioMCPClient
    clients: Dict[str, MCPClient] = {}
    active: List[MCPServerConfig] = []
    for config in configs:
        try:
            clients[config.name] = build(config)
        except Exception:  # noqa: BLE001 - 单个 server 构造失败不影响其余
            logger.warning("MCP server %s 客户端创建失败，已跳过", config.name, exc_info=True)
            continue
        active.append(config)
    if not active:
        return MCPToolCatalog()
    tools = await collect_tools(active, clients=clients)
    return build_catalog(tools, active, clients=clients)


async def list_mcp_tool_definitions(
    *, factory: Optional[Callable[[MCPServerConfig], MCPClient]] = None
) -> List[Dict[str, Any]]:
    """把启用 server 的白名单工具转成 provider function schema（使用安全别名）。

    开关关闭或无有效配置时返回空列表，且不会创建任何 client。
    """
    return (await load_catalog(factory=factory)).definitions()
