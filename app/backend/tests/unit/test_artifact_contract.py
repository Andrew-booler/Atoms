from services import acceptance_assertions, artifact_contract

REQUIREMENT_2 = "做一个 2048 游戏，开局 2 枚棋子、初始 0 分，重开后也是 2 枚；最高分要保存"
REQUIREMENT_4 = "把初始棋子数从 2 改成 4"


def _contract_2():
    return artifact_contract.build_contract(REQUIREMENT_2)


def test_2048_contract_separates_initial_state_and_display_samples():
    contract = _contract_2()

    assert contract.app.type == "game.2048"
    assert contract.state_value("tiles.count") == 2
    assert contract.state_value("score") == 0
    assert contract.state_value("board.rows") == 4
    assert contract.state_value("board.cols") == 4
    assert {sample.runtime for sample in contract.display_samples} == {False}
    assert contract.state_entry("tiles.count").source == "user_explicit"
    assert contract.state_entry("board.rows").source == "domain_default"

    assertions = artifact_contract.assertions_from_contract(contract)
    by_id = {item.id: item for item in assertions}
    assert by_id["tiles_initial"].expectation.checks[0].equals == 2
    assert by_id["score_initial"].expectation.checks[0].equals == 0
    assert by_id["restart_resets"].expectation.checks[0].equals == 2
    assert by_id["restart_resets"].expectation.steps[0].selector == "#restart"


def test_contract_change_2_to_4_updates_restart_and_assertions_but_not_parent():
    parent = _contract_2()
    changed = artifact_contract.build_contract(
        REQUIREMENT_4,
        revision_note=REQUIREMENT_4,
        base_version_id=7,
        parent=parent,
    )

    assert changed.state_value("tiles.count") == 4
    assert parent.state_value("tiles.count") == 2
    assert changed.state_entry("tiles.count").source == "user_explicit"
    assertions = artifact_contract.assertions_from_contract(changed)
    by_id = {item.id: item for item in assertions}
    assert by_id["tiles_initial"].expectation.checks[0].equals == 4
    assert by_id["restart_resets"].expectation.checks[0].equals == 4
    assert by_id["restart_resets"].expectation.checks[1].equals == 0


def test_display_samples_are_not_in_runtime_initial_state_prompt():
    contract = _contract_2()
    blocks = artifact_contract.contract_prompt_blocks(contract)

    assert '"key": "tiles.count"' in blocks["initial_state"]
    assert "128" not in blocks["initial_state"]
    assert "6" not in blocks["initial_state"]
    assert '"runtime": false' in blocks["display_samples"]
    assert "128" in blocks["display_samples"]


def test_outline_conflict_blocks_but_explicit_update_can_override():
    desired = _contract_2()
    outline = {
        "title": "2048",
        "sections": [{"key": "board"}],
        "contract": desired.to_payload(),
    }
    outline["contract"]["initial_state"] = [
        dict(item, value=6) if item["key"] == "tiles.count" else item
        for item in outline["contract"]["initial_state"]
    ]

    try:
        artifact_contract.reconcile_outline_contract(outline, desired)
    except artifact_contract.ContractConflictError as exc:
        assert exc.conflicts[0]["key"] == "tiles.count"
    else:
        raise AssertionError("核心初始状态冲突必须阻断")

    reconciled, _, report = artifact_contract.reconcile_outline_contract(
        outline, desired, allow_core_update=True
    )
    assert report["overridden"] == ["tiles.count"]
    assert reconciled["contract"]["initial_state"][3]["value"] == 2


def test_classify_assertions_marks_old_contract_assertions_superseded():
    parent = _contract_2()
    changed = artifact_contract.build_contract(
        REQUIREMENT_4,
        revision_note=REQUIREMENT_4,
        parent=parent,
    )
    parent_assertions = artifact_contract.assertions_from_contract(parent)
    fresh, regression, superseded = acceptance_assertions.classify_assertions_with_superseded(
        artifact_contract.assertions_from_contract(changed),
        parent_assertions,
    )

    superseded_ids = {item.id for item in superseded}
    assert "tiles_initial" in superseded_ids
    assert "restart_resets" in superseded_ids
    assert "score_initial" not in superseded_ids
    regression_ids = {item.id for item in regression}
    assert "tiles_initial" not in regression_ids
    assert "score_initial" in regression_ids


def test_score_display_change_adds_target_assertion():
    parent = _contract_2()
    changed = artifact_contract.build_contract(
        "把分数显示改成 100 分",
        revision_note="把分数显示改成 100 分",
        parent=parent,
    )
    assertions = artifact_contract.assertions_from_contract(changed)

    assert changed.state_value("score") == 100
    assert "score_expected" in {item.id for item in assertions}


def test_generic_contract_does_not_invent_2048_defaults():
    contract = artifact_contract.build_contract("做一个待办清单")

    assert contract.app.type == "generic"
    assert contract.initial_state == []
    assert contract.display_samples == []
    assert all(item.id != "inv.tiles.initial" for item in contract.invariants)
