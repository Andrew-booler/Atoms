"""Phase 5 问题卡：provider 输出校验、答案归一化与需求拼装。"""
import pytest

from services import agent_orchestrator, question_card, studio_output


def test_normalize_questions_accepts_provider_payload():
    questions = question_card.normalize_questions(
        {
            "questions": [
                {"id": "audience", "prompt": "给谁用？", "options": ["个人", "团队"]},
                {"prompt": "核心功能？"},
            ]
        }
    )

    assert questions == [
        {"id": "audience", "prompt": "给谁用？", "options": ["个人", "团队"]},
        {"id": "q2", "prompt": "核心功能？", "options": []},
    ]


def test_normalize_questions_returns_empty_for_missing_payload():
    assert question_card.normalize_questions(None) == []
    assert question_card.normalize_questions({"questions": []}) == []
    assert question_card.normalize_questions("oops") == []


@pytest.mark.parametrize(
    "payload,reason",
    [
        ({"questions": ["纯文本"]}, "问题项必须是对象"),
        ({"questions": [{"prompt": "   "}]}, "问题缺少描述"),
        ({"questions": [{"id": "a", "prompt": "x"}, {"id": "a", "prompt": "y"}]}, "问题 id 重复"),
        ({"questions": [{"prompt": "x", "options": "个人"}]}, "问题选项必须是数组"),
    ],
)
def test_normalize_questions_rejects_invalid_payload(payload, reason):
    with pytest.raises(question_card.QuestionPayloadError, match=reason):
        question_card.normalize_questions(payload)


def test_normalize_questions_caps_question_and_option_counts():
    questions = question_card.normalize_questions(
        {
            "questions": [
                {"prompt": f"问题{index}", "options": [f"选项{n}" for n in range(10)]}
                for index in range(5)
            ]
        }
    )

    assert len(questions) == question_card.MAX_QUESTIONS
    assert all(len(item["options"]) == question_card.MAX_OPTIONS for item in questions)


def test_normalize_answers_requires_every_question_and_rejects_unknown_ids():
    questions = [
        {"id": "a", "prompt": "A", "options": []},
        {"id": "b", "prompt": "B", "options": []},
    ]

    assert question_card.normalize_answers(
        questions, [{"id": "b", "answer": "2"}, {"id": "a", "answer": "1"}]
    ) == {"a": "1", "b": "2"}

    with pytest.raises(question_card.QuestionPayloadError, match="未回答"):
        question_card.normalize_answers(questions, [{"id": "a", "answer": "1"}])
    with pytest.raises(question_card.QuestionPayloadError, match="未知问题"):
        question_card.normalize_answers(
            questions,
            [
                {"id": "a", "answer": "1"},
                {"id": "b", "answer": "2"},
                {"id": "c", "answer": "3"},
            ],
        )
    with pytest.raises(question_card.QuestionPayloadError, match="缺少问题 id 或内容"):
        question_card.normalize_answers(questions, [{"id": "a", "answer": " "}])


def test_compose_requirement_keeps_original_and_appends_answers():
    questions = [
        {"id": "a", "prompt": "给谁用？", "options": []},
        {"id": "b", "prompt": "核心功能？", "options": []},
    ]
    answers = {"a": "个人", "b": "记录饮水"}

    text = question_card.compose_requirement("做一个饮水页", questions, answers)

    assert text.startswith("做一个饮水页\n\n补充信息（来自问题卡）：")
    assert "- 给谁用？：个人" in text
    assert "- 核心功能？：记录饮水" in text
    assert question_card.serialize_answers(questions, answers)[0] == {
        "id": "a",
        "prompt": "给谁用？",
        "answer": "个人",
    }


async def test_mock_provider_questions_are_deterministic():
    provider = studio_output.MockOutputProvider()

    first = await provider.questions("做一个饮水页")
    second = await provider.questions("另一个需求")

    assert first == second
    assert [item["id"] for item in first["questions"]] == ["audience", "scope"]


async def test_orchestrator_questions_are_switch_gated(monkeypatch):
    class _Provider(studio_output.MockOutputProvider):
        def __init__(self):
            self.calls = 0

        async def questions(self, requirement, **kwargs):
            self.calls += 1
            return await super().questions(requirement, **kwargs)

    provider = _Provider()
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)
    disabled = agent_orchestrator.AgentOrchestrator(provider, enabled=False)
    assert await disabled.questions("需求") == []
    assert provider.calls == 0

    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")
    enabled = agent_orchestrator.AgentOrchestrator(provider)
    questions = await enabled.questions("@产品经理 需求", profile="balanced")
    assert [item["id"] for item in questions] == ["audience", "scope"]
    assert provider.calls == 1


async def test_orchestrator_questions_reject_unknown_mention(monkeypatch):
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")
    orchestrator = agent_orchestrator.AgentOrchestrator(
        studio_output.MockOutputProvider()
    )

    with pytest.raises(Exception) as excinfo:
        await orchestrator.questions("@nobody 需求")

    assert getattr(excinfo.value, "code", None) == "AGENT_ROLE_UNKNOWN"
