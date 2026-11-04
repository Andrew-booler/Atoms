"""Phase 5 ①：角色注册表与交接记录数据模型。"""
import pytest

from models.agent_handoffs import AgentHandoff
from services import agent_roles


def test_registry_defines_core_roles():
    roles = agent_roles.list_roles()

    assert [role.key for role in roles] == ["team_leader", "architect", "engineer", "reviewer"]
    for role in roles:
        assert role.label
        assert role.responsibility
        assert role.tools
        assert role.output_contract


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
