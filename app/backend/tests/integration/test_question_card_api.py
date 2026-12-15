"""Phase 5 问题卡：追问、回答、幂等与多租户隔离。

真实路由 + 真实 PostgreSQL；AI 边界仍由测试宿主受控提供者（零真实调用）。
"""
API = "/api/v1/studio"
FLAG = "APP_MULTI_AGENT_ENABLED"
REQ = "增加备注"


async def _create_project(client, name: str = "问题卡", headers=None) -> int:
    response = await client.post(
        f"{API}/projects", json={"name": name, "description": ""}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _ask(client, project_id: int, requirement: str = REQ):
    return await client.post(
        f"{API}/projects/{project_id}/questions",
        json={"requirement": requirement},
    )


async def _messages(client, project_id: int):
    response = await client.get(f"{API}/projects/{project_id}")
    assert response.status_code == 200, response.text
    return response.json()["messages"]


async def test_questions_disabled_returns_empty_without_writing(client, monkeypatch):
    """开关关闭：零 provider 调用、零问题消息，前端保持单 Agent 流程。"""
    monkeypatch.delenv(FLAG, raising=False)
    project_id = await _create_project(client, "关闭问题卡")

    response = await _ask(client, project_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["questions"] == []
    assert body["message"] is None
    assert [item for item in await _messages(client, project_id) if item["kind"] == "question"] == []


async def test_question_card_flow_and_idempotent_answer(client, monkeypatch):
    """开启：追问落库为 kind=question；回答后拼回需求并标记 answered。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "问题卡流程")

    asked = await _ask(client, project_id, "@产品经理 增加备注")
    assert asked.status_code == 200, asked.text
    question = asked.json()["message"]
    assert question["kind"] == "question"
    assert question["meta"]["answered"] is False
    assert question["meta"]["requirement"] == "@产品经理 增加备注"
    assert [item["id"] for item in asked.json()["questions"]] == ["audience", "scope"]

    answer = await client.post(
        f"{API}/projects/{project_id}/questions/{question['id']}/answer",
        json={
            "answers": [
                {"id": "audience", "answer": "团队"},
                {"id": "scope", "answer": "增加备注"},
            ]
        },
    )
    assert answer.status_code == 200, answer.text
    payload = answer.json()
    assert payload["requirement"].startswith("@产品经理 增加备注")
    assert "- 这个原型主要给谁使用？：团队" in payload["requirement"]
    assert payload["message"]["kind"] == "answer"

    stored = next(
        item for item in await _messages(client, project_id) if item["kind"] == "question"
    )
    assert stored["meta"]["answered"] is True
    assert stored["meta"]["answers"][1] == {
        "id": "scope",
        "prompt": "首版必须包含哪些核心功能？",
        "answer": "增加备注",
    }

    repeat = await client.post(
        f"{API}/projects/{project_id}/questions/{question['id']}/answer",
        json={"answers": [{"id": "audience", "answer": "个人"}, {"id": "scope", "answer": "x"}]},
    )
    assert repeat.status_code == 409


async def test_answer_requires_all_questions(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "缺答案")
    question = (await _ask(client, project_id)).json()["message"]

    response = await client.post(
        f"{API}/projects/{project_id}/questions/{question['id']}/answer",
        json={"answers": [{"id": "audience", "answer": "个人"}]},
    )

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "INTERNAL_VALIDATION_FAILED"


async def test_question_card_is_user_scoped(client, other_headers, monkeypatch):
    """问题消息按 user_id + project_id 隔离：越权回答与读取统一 404。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "私有问题卡")
    question = (await _ask(client, project_id)).json()["message"]

    answer = await client.post(
        f"{API}/projects/{project_id}/questions/{question['id']}/answer",
        json={"answers": [{"id": "audience", "answer": "个人"}, {"id": "scope", "answer": "x"}]},
        headers=other_headers,
    )
    assert answer.status_code == 404
    assert answer.json()["code"] == "RESOURCE_NOT_FOUND"

    detail = await client.get(f"{API}/projects/{project_id}", headers=other_headers)
    assert detail.status_code == 404
