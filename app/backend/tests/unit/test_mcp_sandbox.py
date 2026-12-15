"""Phase 6：MCP 容器隔离与出站限制单元测试（零真实 Docker、零网络、零子进程）。

覆盖：默认 docker 模式与镜像必填、host 模式显式开关、network 只允许 none、
挂载根目录约束与 Docker socket 拒绝、容器参数硬化与资源限制、
默认连接器生成的 docker 命令、启动失败映射到固定错误码。
"""

import json
import sys

import pytest

from core import error_codes
from services import mcp_client
from services.mcp_client import (
    SANDBOX_DOCKER,
    SANDBOX_HOST,
    MCPCallError,
    MCPServerConfig,
    StdioMCPClient,
    launch_command,
)

FLAG = mcp_client.MCP_ENABLED_FLAG
SERVERS = mcp_client.MCP_SERVERS_FLAG
ALLOW_UNSANDBOXED = mcp_client.MCP_ALLOW_UNSANDBOXED_FLAG
MOUNT_ROOTS = mcp_client.MCP_MOUNT_ROOTS_FLAG


def _parse(item) -> list:
    return mcp_client.parse_server_configs(json.dumps([item]))


def _sandbox(**kwargs) -> dict:
    base = {"image": "alpine:3.20"}
    base.update(kwargs)
    return base


def test_docker_mode_requires_valid_image():
    assert _parse({"name": "demo", "command": "python"}) == []
    assert _parse({"name": "demo", "command": "python", "sandbox": {}}) == []
    for image in ("", "-rm", "alpine; rm -rf /", "al pine", "a/$HOME"):
        assert _parse({"name": "demo", "command": "python", "sandbox": _sandbox(image=image)}) == []


def test_docker_launch_command_hardening_and_limits(tmp_path, monkeypatch):
    source = tmp_path / "data"
    source.mkdir()
    monkeypatch.setenv(MOUNT_ROOTS, str(tmp_path))
    configs = _parse(
        {
            "name": "demo",
            "command": "python",
            "args": ["-m", "srv"],
            "allowed_tools": ["search"],
            "sandbox": _sandbox(
                mounts=[{"source": str(source), "target": "/data"}],
                memory="256m",
                cpus=0.5,
                pids_limit=64,
                user="1000:1000",
            ),
        }
    )

    assert len(configs) == 1
    config = configs[0]
    assert config.sandbox_mode == SANDBOX_DOCKER
    command, args = launch_command(config)

    assert command == "docker"
    assert args[:3] == ["run", "--rm", "-i"]
    for flag, value in (
        ("--network", "none"),
        ("--tmpfs", "/tmp"),
        ("--cap-drop", "ALL"),
        ("--security-opt", "no-new-privileges"),
        ("--memory", "256m"),
        ("--cpus", "0.5"),
        ("--pids-limit", "64"),
        ("--user", "1000:1000"),
    ):
        assert flag in args
        assert args[args.index(flag) + 1] == value
    assert "--read-only" in args
    expected_mount = f"type=bind,source={mcp_client._normalize_host_path(str(source))},target=/data,readonly"
    assert expected_mount in args
    # 镜像 + 容器内命令在最后；不挂 socket、不注入宿主环境变量。
    assert args[-4:] == ["alpine:3.20", "python", "-m", "srv"]
    assert "-e" not in args and "--env" not in args
    assert "-v" not in args and "--volume" not in args
    assert all("docker.sock" not in arg for arg in args)


def test_host_mode_requires_explicit_allow_flag(monkeypatch):
    item = {"name": "demo", "command": "python", "sandbox": {"mode": "host"}}

    monkeypatch.delenv(ALLOW_UNSANDBOXED, raising=False)
    assert _parse(item) == []

    monkeypatch.setenv(ALLOW_UNSANDBOXED, "true")
    configs = _parse(item)

    assert len(configs) == 1
    assert configs[0].sandbox_mode == SANDBOX_HOST
    assert launch_command(configs[0]) == ("python", [])


def test_network_other_than_none_is_rejected():
    assert _parse({"name": "demo", "command": "python", "sandbox": _sandbox(network="bridge")}) == []
    assert _parse({"name": "demo", "command": "python", "sandbox": _sandbox(network="host")}) == []


def test_mount_must_stay_inside_allowed_roots(tmp_path, monkeypatch):
    allowed = tmp_path / "allowed"
    inside = allowed / "data"
    outside = tmp_path / "outside"
    for path in (inside, outside):
        path.mkdir(parents=True)

    def item(source):
        return {
            "name": "demo",
            "command": "python",
            "sandbox": _sandbox(mounts=[{"source": str(source), "target": "/data"}]),
        }

    monkeypatch.setenv(MOUNT_ROOTS, str(allowed))
    assert _parse(item(outside)) == []
    assert len(_parse(item(inside))) == 1

    # 未配置允许根目录时一律拒绝，避免默认放开整个文件系统。
    monkeypatch.delenv(MOUNT_ROOTS, raising=False)
    assert _parse(item(inside)) == []


def test_mount_rejects_docker_socket_and_bad_targets(tmp_path, monkeypatch):
    monkeypatch.setenv(MOUNT_ROOTS, str(tmp_path))

    def item(target, source=None):
        return {
            "name": "demo",
            "command": "python",
            "sandbox": _sandbox(mounts=[{"source": source or str(tmp_path), "target": target}]),
        }

    assert _parse(item("/sock", str(tmp_path / "docker.sock"))) == []
    assert _parse(item("data")) == []
    assert _parse(item("/data/../etc")) == []
    assert _parse(item("/data", "relative/path")) == []
    assert len(_parse(item("/data"))) == 1


@pytest.mark.parametrize(
    "sandbox",
    [
        {"memory": "1g; rm -rf /"},
        {"memory": "0"},
        {"cpus": 0},
        {"cpus": 100},
        {"cpus": "2"},
        {"pids_limit": 0},
        {"pids_limit": 200000},
        {"user": "root;id"},
        {"user": ""},
    ],
)
def test_invalid_resource_limits_are_rejected(sandbox):
    assert _parse({"name": "demo", "command": "python", "sandbox": _sandbox(**sandbox)}) == []


def test_default_connector_launches_docker(monkeypatch):
    import mcp
    from mcp.client import stdio as stdio_module

    recorded = {}

    class _FakeParams:
        def __init__(self, **kwargs):
            recorded["params"] = kwargs

    class _FakeClient:
        def __init__(self, params, **kwargs):
            recorded["client"] = (params, kwargs)

    monkeypatch.setattr(mcp, "Client", _FakeClient)
    monkeypatch.setattr(stdio_module, "StdioServerParameters", _FakeParams)
    config = MCPServerConfig(name="demo", command="python", args=("-m", "srv"), image="alpine:3.20")

    mcp_client._default_connector(config)

    assert recorded["params"]["command"] == "docker"
    assert recorded["params"]["args"] == launch_command(config)[1]
    assert recorded["client"][1]["read_timeout_seconds"] == config.timeout_seconds


class _BrokenConnector:
    async def __aenter__(self):
        raise FileNotFoundError("docker: command not found")

    async def __aexit__(self, *exc_info):
        return False


async def test_startup_failure_maps_to_source_unavailable(caplog):
    config = MCPServerConfig(name="demo", command="python", image="alpine:3.20")
    client = StdioMCPClient(config, connector=lambda _config: _BrokenConnector())

    with pytest.raises(MCPCallError) as excinfo:
        await client.call_tool("search", {"query": "x"})
    assert excinfo.value.code == error_codes.TOOL_SOURCE_UNAVAILABLE
    assert "docker" not in excinfo.value.message

    # 列工具失败只记日志并返回空列表，不影响主流程。
    with caplog.at_level("WARNING"):
        tools = await mcp_client.collect_tools(
            [config], factory=lambda cfg: StdioMCPClient(cfg, connector=lambda _c: _BrokenConnector())
        )
    assert tools == []
    assert "demo" in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="仅验证 Windows 路径大小写归一")
def test_windows_mount_path_is_case_insensitive(tmp_path, monkeypatch):
    allowed = tmp_path / "Allowed"
    data = allowed / "Data"
    data.mkdir(parents=True)
    monkeypatch.setenv(MOUNT_ROOTS, str(allowed))

    configs = _parse(
        {
            "name": "demo",
            "command": "python",
            "sandbox": _sandbox(mounts=[{"source": str(data).upper(), "target": "/data"}]),
        }
    )

    assert len(configs) == 1
    assert configs[0].mounts[0][0] == mcp_client._normalize_host_path(str(data))
