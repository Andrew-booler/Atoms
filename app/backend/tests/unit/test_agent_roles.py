"""Phase 5 ①：角色注册表与交接记录数据模型。"""
from dataclasses import replace

import pytest

from models.agent_handoffs import AgentHandoff
from services import agent_roles


def test_registry_defines_core_and_extended_roles():
    roles = agent_roles.list_roles()

    assert [role.key for role in roles] == [
        "team_leader",
        "architect",
        "engineer",
        "reviewer",
        "product_manager",
        "data_analyst",
        "deep_researcher",
    ]
    for role in roles:
        assert role.label
        assert role.responsibility
        assert role.tools
        assert role.output_contract
        assert role.aliases


def test_registry_stage_mapping_matches_existing_pipeline():
    assert agent_roles.role_for_stage("plan").key == "team_leader"
    assert agent_roles.role_for_stage("outline").key == "architect"
    assert agent_roles.role_for_stage("artifact").key == "engineer"
    assert agent_roles.role_for_stage("unknown") is None


def test_registry_handoff_chain_is_linear_and_terminates():
    assert agent_roles.next_role("team_leader").key == "architect"
    assert agent_roles.next_role("architect").key == "engineer"
    assert agent_roles.next_role("engineer").key == "reviewer"
    assert agent_roles.next_role("reviewer") is None


def test_registry_lookup_is_case_insensitive_and_unknown_returns_none():
    assert agent_roles.get_role(" Team_Leader ").key == "team_leader"
    assert agent_roles.get_role("nobody") is None


def test_registry_self_check_passes():
    agent_roles.validate_registry()


def test_registry_rejects_duplicate_keys(monkeypatch):
    duplicate = agent_roles.ROLES + (agent_roles.ROLES[0],)
    monkeypatch.setattr(agent_roles, "ROLES", duplicate)

    with pytest.raises(ValueError, match="key 重复"):
        agent_roles.validate_registry()


def test_extended_roles_serve_plan_stage_without_changing_default_chain():
    assert agent_roles.role_for_stage("plan").key == "team_leader"
    assert [
        role.key for role in agent_roles.list_roles() if "plan" in role.stages
    ] == ["team_leader", "product_manager", "data_analyst", "deep_researcher"]
    assert [
        role.key for role in agent_roles.list_roles() if "outline" in role.stages
    ] == ["architect"]
    assert [
        role.key for role in agent_roles.list_roles() if "artifact" in role.stages
    ] == ["engineer"]
    for key in ("product_manager", "data_analyst", "deep_researcher"):
        role = agent_roles.get_role(key)
        assert role.stage is None
        assert role.stages == ("plan",)
        assert role.next_role is None


def test_mention_tokens_resolve_by_key_short_name_and_chinese():
    assert agent_roles.resolve_mention_token("PM").key == "product_manager"
    assert agent_roles.resolve_mention_token("Architect").key == "architect"
    assert agent_roles.resolve_mention_token("数据分析师").key == "data_analyst"
    assert agent_roles.resolve_mention_token("nobody") is None


def test_parse_mentions_collects_roles_and_ignores_email_like_text():
    parsed = agent_roles.parse_mentions(
        "@PM 先收敛范围，再让 @deep_researcher 补充调研；联系 dev@example.com 不算指派。"
    )

    assert [role.key for role in parsed.roles] == ["product_manager", "deep_researcher"]
    assert parsed.primary.key == "product_manager"
    assert parsed.tokens == ("PM", "deep_researcher")
    assert parsed.unknown == ()

    email_only = agent_roles.parse_mentions("联系 dev@example.com 或 sales@corp.cn")
    assert email_only.roles == ()
    assert email_only.unknown == ()


def test_parse_mentions_dedupes_same_role():
    parsed = agent_roles.parse_mentions("@pm 与 @product_manager 是同一角色")

    assert [role.key for role in parsed.roles] == ["product_manager"]
    assert parsed.tokens == ("pm", "product_manager")


def test_parse_mentions_reports_unknown_without_raising():
    parsed = agent_roles.parse_mentions("请 @nobody 和 @pm 一起看")

    assert parsed.unknown == ("nobody",)
    assert parsed.primary.key == "product_manager"


def test_registry_rejects_duplicate_aliases(monkeypatch):
    duplicated = (
        replace(agent_roles.ROLES[0], aliases=("shared",)),
        replace(agent_roles.ROLES[1], aliases=("shared",)),
    )
    monkeypatch.setattr(agent_roles, "ROLES", duplicated)

    with pytest.raises(ValueError, match="别名重复"):
        agent_roles.validate_registry()


def test_registry_rejects_unknown_stage(monkeypatch):
    monkeypatch.setattr(
        agent_roles, "ROLES", (replace(agent_roles.ROLES[0], stages=("deploy",)),)
    )

    with pytest.raises(ValueError, match="未知生成阶段"):
        agent_roles.validate_registry()


def test_handoff_model_is_user_scoped_and_deduped_per_run():
    table = AgentHandoff.__table__

    assert table.name == "agent_handoffs"
    assert table.c.user_id.index is True
    assert table.c.project_id.index is True
    assert table.c.run_id.index is True
    assert {column.name for column in table.columns} >= {
        "user_id",
        "project_id",
        "run_id",
        "seq",
        "from_role",
        "to_role",
        "stage",
        "status",
        "payload",
        "error_code",
    }
    assert any(
        constraint.name == "uq_agent_handoffs_run_seq"
        for constraint in table.constraints
    )
