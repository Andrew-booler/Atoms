"""契约变更审计的纯差异单元测试（零数据库、零网络）。"""
from services import artifact_contract, contract_revision

REQUIREMENT_2 = "做一个 2048 游戏，开局 2 枚棋子、初始 0 分，重开后也是 2 枚；最高分要保存"


def _contract():
    return artifact_contract.build_contract(REQUIREMENT_2)


def test_diff_reports_initial_state_and_component_changes():
    parent = _contract()
    entry = next(
        item for item in parent.to_payload()["initial_state"] if item["key"] == "tiles.count"
    )
    updated, _ = artifact_contract.apply_contract_patch(
        parent,
        {
            "operations": [
                {
                    "op": "upsert",
                    "section": "initial_state",
                    "key": "tiles.count",
                    "value": dict(entry, value=4),
                },
                {"op": "remove", "section": "components", "key": "game_over"},
            ]
        },
    )

    changes = contract_revision.diff_contracts(parent, updated)

    by_key = {(change["section"], change["key"]): change for change in changes}
    assert by_key[("initial_state", "tiles.count")]["op"] == "update"
    assert by_key[("initial_state", "tiles.count")]["before"]["value"] == 2
    assert by_key[("initial_state", "tiles.count")]["after"]["value"] == 4
    assert by_key[("components", "game_over")]["op"] == "remove"


def test_diff_is_empty_for_same_contract_and_ignores_provenance_noise():
    contract = _contract()
    assert contract_revision.diff_contracts(contract, contract) == []

    rebuilt = _contract()
    assert rebuilt.contract_id == contract.contract_id
    assert contract_revision.diff_contracts(contract, rebuilt) == []


def test_diff_from_no_contract_marks_items_as_added():
    contract = _contract()
    changes = contract_revision.diff_contracts(None, contract)
    sections = {change["section"] for change in changes}

    assert {"app", "initial_state", "components", "selectors"} <= sections
    assert all(change["op"] == "add" for change in changes if change["section"] != "app")


def test_revision_payload_parses_changes_json():
    row = contract_revision.StudioContractRevision(
        id=1,
        user_id="u1",
        project_id=2,
        version_id=3,
        iteration_id=4,
        source=contract_revision.SOURCE_MANUAL_EDIT,
        actor=contract_revision.ACTOR_USER,
        changes_json='[{"op": "add", "section": "components", "key": "x"}]',
    )

    payload = contract_revision.revision_payload(row)

    assert payload["source"] == "manual_edit"
    assert payload["actor"] == "user"
    assert payload["changes"][0]["key"] == "x"
