"""产物契约在 Studio 接口链路中的最小闭环。"""
from routers.studio import _plan_request_text
from services import studio_output

API = "/api/v1/studio"
REQUIREMENT_2 = "做一个 2048 游戏，开局 2 枚棋子、初始 0 分，重开后也是 2 枚；最高分要保存"
REQUIREMENT_4 = "把初始棋子数从 2 改成 4"


def _state_value(contract: dict, key: str):
    return next(
        (item["value"] for item in contract.get("initial_state", []) if item.get("key") == key),
        None,
    )


async def test_contract_plan_artifact_and_version_detail(client):
    project = (
        await client.post(f"{API}/projects", json={"name": "契约闭环", "description": ""})
    ).json()
    fixture = studio_output.fixture(REQUIREMENT_2)
    plan_summary = _plan_request_text(fixture["plan"])

    plan = await client.post(
        f"{API}/projects/{project['id']}/plan",
        json={"requirement": REQUIREMENT_2},
    )
    assert plan.status_code == 200
    contract = plan.json()["plan"]["contract"]
    assert contract["app"]["type"] == "game.2048"
    assert _state_value(contract, "tiles.count") == 2
    assert _state_value(contract, "score") == 0
    assert all(sample["runtime"] is False for sample in contract["display_samples"])
    assert {sample["value"] for sample in contract["display_samples"]} >= {128, 2048, 6, 4}

    artifact = await client.post(
        f"{API}/projects/{project['id']}/artifact",
        json={
            "requirement": REQUIREMENT_2,
            "plan_summary": plan_summary,
            "outline": fixture["outline"],
        },
    )
    assert artifact.status_code == 200
    version_id = artifact.json()["version"]["id"]

    detail = await client.get(f"{API}/versions/{version_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["contract_status"] == "stored"
    assert _state_value(body["contract"], "tiles.count") == 2
    assert body["contract"]["provenance"]["requirement_quote"] == REQUIREMENT_2

    changed = await client.post(
        f"{API}/projects/{project['id']}/changes",
        json={
            "requirement": REQUIREMENT_4,
            "revision_note": REQUIREMENT_4,
            "plan_summary": plan_summary,
            "outline": fixture["outline"],
            "base_version_id": version_id,
            "change_kind": "revision",
            "generation_mode": "full",
        },
    )
    assert changed.status_code == 200
    changed_id = changed.json()["version"]["id"]

    changed_detail = await client.get(f"{API}/versions/{changed_id}")
    old_detail = await client.get(f"{API}/versions/{version_id}")
    assert changed_detail.status_code == 200
    assert old_detail.status_code == 200
    assert _state_value(changed_detail.json()["contract"], "tiles.count") == 4
    assert _state_value(old_detail.json()["contract"], "tiles.count") == 2


async def test_manual_version_without_contract_is_marked_missing(client):
    project = (
        await client.post(f"{API}/projects", json={"name": "无契约", "description": ""})
    ).json()

    saved = await client.post(
        f"{API}/projects/{project['id']}/changes",
        json={
            "requirement": "手动编辑",
            "html": "<!doctype html><html><body><h1>手动</h1></body></html>",
            "change_kind": "manual_edit",
        },
    )
    assert saved.status_code == 200
    version_id = saved.json()["version"]["id"]

    detail = await client.get(f"{API}/versions/{version_id}")
    assert detail.status_code == 200
    assert detail.json()["contract"] is None
    assert detail.json()["contract_status"] == "missing"
