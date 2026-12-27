"""Phase 7：security_scan 内置工具接口集成测试（真实路由/PostgreSQL，零 AI 调用）。"""
from routers.studio import _plan_request_text
from services import studio_output, tool_executor

API = "/api/v1/studio"
FLAG = tool_executor.TOOL_FRAMEWORK_FLAG
REQ = "增加备注"


async def _create_project(client, name: str = "安全扫描", headers=None) -> int:
    response = await client.post(
        f"{API}/projects", json={"name": name, "description": ""}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _build_artifact(client, project_id: int, requirement: str = REQ) -> None:
    assert (
        await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": requirement})
    ).status_code == 200
    fixture = studio_output.fixture(requirement)
    assert (
        await client.post(
            f"{API}/projects/{project_id}/outline",
            json={"requirement": requirement, "plan_summary": _plan_request_text(fixture["plan"])},
        )
    ).status_code == 200
    assert (
        await client.post(
            f"{API}/projects/{project_id}/artifact",
            json={
                "requirement": requirement,
                "plan_summary": _plan_request_text(fixture["plan"]),
                "outline": fixture["outline"],
            },
        )
    ).status_code == 200


async def _run_scan(client, project_id: int, headers=None):
    return await client.post(
        f"{API}/projects/{project_id}/tools/security_scan/run",
        json={"input": {}},
        headers=headers,
    )


async def test_security_scan_returns_structured_report(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    await _build_artifact(client, project_id)

    response = await _run_scan(client, project_id)
    assert response.status_code == 200, response.text
    output = response.json()["output"]
    assert output["available"] is True
    assert output["version_tag"] is None
    assert output["status"] == "findings"
    assert output["blocked"] is False
    assert output["summary"]["inline_scripts"] is True
    assert output["summary"]["missing_csp"] is True
    rules = {item["rule"] for item in output["findings"]}
    assert {"inline_script", "missing_csp"} <= rules
    assert output["source"] == "version:draft"


async def test_security_scan_without_artifact(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "空项目")

    response = await _run_scan(client, project_id)
    assert response.status_code == 200, response.text
    assert response.json()["output"] == {"available": False}


async def test_security_scan_is_user_scoped(client, other_headers, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    await _build_artifact(client, project_id)

    response = await _run_scan(client, project_id, headers=other_headers)
    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"


async def test_security_scan_is_listed_as_readonly_tool(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    listing = await client.get(f"{API}/tools")
    assert listing.status_code == 200
    tools = {tool["name"]: tool for tool in listing.json()["tools"]}
    assert tools["security_scan"]["operation"] == "read"
    assert tools["security_scan"]["permission"] == "artifact:read"
    assert tools["security_scan"]["available"] is True
