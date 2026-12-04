"""用户自选 AI 接入集成测试：多配置 CRUD、默认命名、上限、跨用户隔离与 mock 探测。"""
import httpx
import pytest

from services import user_ai_config

API = "/api/v1/user/ai-config"
PAYLOAD = {
    "base_url": "https://api.example/v1",
    "api_key": "sk-1234567890abcd",
    "model": "demo-model",
}


async def test_get_unconfigured_returns_empty_list(client):
    response = await client.get(API)
    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is False
    assert body["configs"] == []
    assert body["max_configs"] == 4


async def test_create_then_get_returns_masked_key_only(client):
    response = await client.post(API, json={**PAYLOAD, "name": "我的模型"})
    assert response.status_code == 201
    body = response.json()
    assert body["configured"] is True
    assert len(body["configs"]) == 1
    item = body["configs"][0]
    assert item["name"] == "我的模型"
    assert item["base_url"] == "https://api.example/v1"
    assert item["model"] == "demo-model"
    assert item["api_key_masked"] == "sk-****abcd"
    assert body["message"] == "已添加自选模型。"
    assert PAYLOAD["api_key"] not in response.text

    again = await client.get(API)
    assert again.json()["configs"][0]["api_key_masked"] == "sk-****abcd"
    assert PAYLOAD["api_key"] not in again.text


async def test_blank_name_generates_model_number(client):
    first = await client.post(API, json=PAYLOAD)
    second = await client.post(API, json=PAYLOAD)
    assert first.status_code == 201
    assert second.status_code == 201
    assert [item["name"] for item in second.json()["configs"]] == ["模型1", "模型2"]


async def test_at_most_four_configs(client):
    for index in range(4):
        response = await client.post(API, json=PAYLOAD)
        assert response.status_code == 201
        assert len(response.json()["configs"]) == index + 1

    rejected = await client.post(API, json=PAYLOAD)
    assert rejected.status_code == 409
    assert rejected.json()["code"] == "AI_CONFIG_LIMIT"
    assert "最多只能添加 4 个" in rejected.json()["message"]


async def test_cross_user_cannot_see_or_delete(client, other_headers):
    created = await client.post(API, json=PAYLOAD)
    config_id = created.json()["configs"][0]["id"]

    other_get = await client.get(API, headers=other_headers)
    assert other_get.status_code == 200
    assert other_get.json()["configured"] is False

    other_delete = await client.delete(f"{API}/{config_id}", headers=other_headers)
    assert other_delete.status_code == 404
    assert other_delete.json()["code"] == "RESOURCE_NOT_FOUND"

    # 本人配置不受影响。
    mine = await client.get(API)
    assert mine.json()["configured"] is True


async def test_delete_one_config(client):
    created = await client.post(API, json=PAYLOAD)
    config_id = created.json()["configs"][0]["id"]

    response = await client.delete(f"{API}/{config_id}")
    assert response.status_code == 200
    assert response.json()["configured"] is False
    assert response.json()["configs"] == []

    missing = await client.delete(f"{API}/{config_id}")
    assert missing.status_code == 404


@pytest.fixture
def mock_transport(monkeypatch):
    def install(handler):
        monkeypatch.setattr(user_ai_config, "HTTP_TRANSPORT", httpx.MockTransport(handler))

    return install


async def test_test_endpoint_success_with_mock_transport(client, mock_transport):
    mock_transport(lambda request: httpx.Response(200, json={"data": []}))
    await client.post(API, json=PAYLOAD)

    response = await client.post(f"{API}/test")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert "连接成功" in body["message"]
    assert PAYLOAD["api_key"] not in response.text


async def test_test_endpoint_401_has_locating_message(client, mock_transport):
    mock_transport(lambda request: httpx.Response(401, json={"error": "unauthorized"}))
    await client.post(API, json=PAYLOAD)

    response = await client.post(f"{API}/test")
    body = response.json()
    assert body["ok"] is False
    assert body["status_code"] == 401
    assert "401" in body["message"]
    assert PAYLOAD["api_key"] not in response.text


async def test_test_endpoint_requires_config(client):
    response = await client.post(f"{API}/test")
    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"
