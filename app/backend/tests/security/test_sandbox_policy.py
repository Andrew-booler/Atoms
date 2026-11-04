"""Phase 7 沙箱门禁：对实际 docker run 参数检查隔离、端口与出站风险。"""
from pathlib import Path

from services.execution import SANDBOX_NETWORK_MODE, build_run_command
from services.security_scan import BLOCKING_SEVERITIES, evaluate_sandbox_policy


def _actual_command() -> list[str]:
    return build_run_command(
        container_name="atoms-sandbox-test",
        sandbox_id="test",
        cpu_limit=0.5,
        memory_limit="128m",
        pids_limit=64,
        port=52341,
        workspace=Path("/tmp/ws"),
        nginx_conf=Path("/tmp/nginx.conf"),
        sandbox_image="nginx:alpine",
    )


def _rules(report: dict) -> set[str]:
    return {item["rule"] for item in report["findings"]}


def test_actual_sandbox_has_required_isolation_controls():
    report = evaluate_sandbox_policy(_actual_command())
    controls = report["controls"]
    assert controls["read_only_rootfs"] is True
    assert controls["cap_drop_all"] is True
    assert controls["no_new_privileges"] is True
    assert controls["resource_limits"] is True
    assert controls["loopback_only_port"] is True
    assert controls["readonly_mounts"] is True
    assert controls["tmpfs_noexec"] is True
    assert controls["auto_remove"] is True
    assert controls["privileged"] is False
    assert controls["docker_socket_mount"] is False
    assert controls["added_capabilities"] is False
    assert report["network_mode"] == SANDBOX_NETWORK_MODE
    assert not [f for f in report["findings"] if f["severity"] in BLOCKING_SEVERITIES]


def test_actual_sandbox_flags_outbound_network_risk():
    report = evaluate_sandbox_policy(_actual_command())
    if report["network_mode"] != "none":
        assert "sandbox_outbound_network" in _rules(report)
        assert report["blocked"] is False


def test_tampered_sandbox_is_blocked():
    argv = _actual_command()
    argv.remove("--read-only")
    argv.remove("--cap-drop=ALL")
    argv.remove("--security-opt=no-new-privileges")
    index = argv.index("-p")
    argv[index + 1] = "8080:80"
    argv[argv.index(f"--network={SANDBOX_NETWORK_MODE}")] = "--network=host"
    argv.append("--privileged")

    report = evaluate_sandbox_policy(argv)
    assert report["blocked"] is True
    assert {
        "sandbox_missing_readonly_rootfs",
        "sandbox_missing_cap_drop",
        "sandbox_missing_no_new_privileges",
        "sandbox_port_not_loopback",
        "sandbox_host_network",
        "sandbox_privileged",
    } <= _rules(report)


def test_network_none_removes_outbound_finding():
    argv = _actual_command()
    argv[argv.index(f"--network={SANDBOX_NETWORK_MODE}")] = "--network=none"
    report = evaluate_sandbox_policy(argv)
    assert report["network_mode"] == "none"
    assert "sandbox_outbound_network" not in _rules(report)


def test_docker_socket_mount_is_critical():
    argv = _actual_command() + ["-v", "/var/run/docker.sock:/var/run/docker.sock"]
    report = evaluate_sandbox_policy(argv)
    assert "sandbox_docker_socket" in _rules(report)
    assert report["blocked"] is True
