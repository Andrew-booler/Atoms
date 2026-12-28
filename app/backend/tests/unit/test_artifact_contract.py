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
    assert by_id["board_cells"].expectation.checks[0].equals == 16
    assert by_id["board_cells"].missing_target == "not_applicable"
    restart_checks = {
        check.selector: check.equals for check in by_id["restart_resets"].expectation.checks
    }
    assert restart_checks[".tile"] == 2
    assert restart_checks["#score"] == 0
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
    restart_checks = {
        check.selector: check.equals for check in by_id["restart_resets"].expectation.checks
    }
    assert restart_checks[".tile"] == 4
    assert restart_checks["#score"] == 0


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


def test_invalid_inline_contract_is_replaced_by_plan_contract():
    desired = _contract_2()
    outline = {"title": "2048", "sections": [{"key": "board"}], "contract": {"bad": "shape"}}

    reconciled, contract, report = artifact_contract.reconcile_outline_contract(
        outline, desired
    )

    assert contract.contract_id == desired.contract_id
    assert reconciled["contract"]["initial_state"]
    assert report["replaced_invalid_contract"] is True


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


def _generic_3x3_contract():
    return artifact_contract.ArtifactContract.model_validate(
        {
            "contract_version": 1,
            "contract_id": "fixture-3x3",
            "app": {
                "type": "grid3x3",
                "label": "3×3 网格",
                "runtime_kind": "interactive",
                "source": "user_explicit",
                "confidence": "high",
            },
            "invariants": [
                {
                    "id": "inv.grid",
                    "statement": "3×3 网格共 9 格",
                    "kind": "grid",
                    "component_id": "grid",
                    "selector_id": "sel.cell",
                    "params": {"rows": 3, "cols": 3, "assertion_id": "grid_cells"},
                    "source": "user_explicit",
                    "evidence": "3×3 网格",
                }
            ],
            "initial_state": [
                {
                    "key": "items.count",
                    "value": 3,
                    "value_type": "int",
                    "apply_on": "launch_and_restart",
                    "source": "user_explicit",
                    "evidence": "开局 3 个",
                    "required": True,
                    "component_id": "grid",
                    "selector_id": "sel.filled",
                    "assertion": "count",
                    "assertion_id": "items_initial",
                },
                {
                    "key": "counter",
                    "value": 0,
                    "value_type": "int",
                    "apply_on": "launch_and_restart",
                    "source": "user_explicit",
                    "evidence": "初始计数 0",
                    "required": True,
                    "component_id": "counter",
                    "selector_id": "sel.counter",
                    "assertion": "value",
                    "assertion_id": "counter_initial",
                },
            ],
            "display_samples": [],
            "components": [
                {"id": "grid", "name": "网格", "role": "board", "source": "user_explicit"},
                {"id": "counter", "name": "计数", "role": "score", "source": "user_explicit"},
                {"id": "reset", "name": "重开", "role": "control", "source": "user_explicit"},
            ],
            "selectors": [
                {"id": "sel.grid", "component_id": "grid", "selector": ".grid", "source": "user_explicit"},
                {"id": "sel.cell", "component_id": "grid", "selector": ".grid .cell", "source": "user_explicit"},
                {"id": "sel.filled", "component_id": "grid", "selector": ".grid .filled", "source": "user_explicit"},
                {"id": "sel.counter", "component_id": "counter", "selector": "#counter", "source": "user_explicit"},
                {"id": "sel.reset", "component_id": "reset", "selector": "#reset", "source": "user_explicit"},
            ],
            "features": [
                {"id": "f.reset", "statement": "重开后回到 3 个和 0", "source": "user_explicit"}
            ],
            "storage_keys": [
                {
                    "key": "fixture.counter",
                    "purpose": "刷新后计数保持",
                    "scope": "local",
                    "on_missing": "zero",
                    "selector_id": "sel.counter",
                    "assertion": "value",
                    "expected": 0,
                    "source": "user_explicit",
                }
            ],
            "events": [
                {
                    "id": "ev.restart",
                    "kind": "restart",
                    "trigger": "click",
                    "target": "reset",
                    "handler": "重开",
                    "params": {"assertion_id": "restart_resets"},
                    "source": "user_explicit",
                }
            ],
            "dependencies": [],
            "acceptance": [],
            "open_questions": [],
            "provenance": {
                "requirement_digest": "sha256:fixture-3x3",
                "requirement_quote": "做一个 3×3 网格，开局 3 个，计数 0，可重开",
                "created_by": "rules",
                "base_contract_id": None,
            },
        }
    )


def test_generic_assertion_engine_works_for_non_2048_grid():
    contract = _generic_3x3_contract()
    assertions = artifact_contract.assertions_from_contract(contract)
    by_id = {item.id: item for item in assertions}

    assert set(by_id) == {
        "items_initial",
        "counter_initial",
        "grid_cells",
        "restart_resets",
        "persist_fixture_counter",
    }
    assert by_id["grid_cells"].expectation.checks[0].equals == 9
    assert by_id["grid_cells"].target == ".grid .cell"
    assert by_id["grid_cells"].missing_target == "not_applicable"
    assert by_id["items_initial"].expectation.checks[0].equals == 3
    assert by_id["counter_initial"].expectation.checks[0].equals == 0
    restart_checks = {
        check.selector: check.equals for check in by_id["restart_resets"].expectation.checks
    }
    assert restart_checks[".grid .filled"] == 3
    assert restart_checks["#counter"] == 0
    assert by_id["persist_fixture_counter"].primitive == "persistence"
    assert by_id["persist_fixture_counter"].expectation.reload is True
    assert all("2048" not in item.id for item in assertions)


def test_selector_preflight_is_generic_and_includes_2048_tile():
    generic = _generic_3x3_contract()
    generic_targets = {
        item.target
        for item in acceptance_assertions.selector_preflight_assertions(generic)
    }
    assert ".grid .cell" in generic_targets
    assert "#counter" in generic_targets

    game = _contract_2()
    game_targets = {
        item.target
        for item in acceptance_assertions.selector_preflight_assertions(game)
    }
    assert ".tile" in game_targets
    assert ".board .cell" in game_targets
    assert all("2048" not in item.id for item in acceptance_assertions.selector_preflight_assertions(game))


def test_selector_preflight_skips_optional_selector():
    contract = _generic_3x3_contract()
    for selector in contract.selectors:
        if selector.id == "sel.reset":
            selector.required = False

    targets = {
        item.target for item in acceptance_assertions.selector_preflight_assertions(contract)
    }

    assert "#reset" not in targets
    assert "#counter" in targets


def test_generic_engine_skips_grid_when_contract_has_no_selector():
    contract = _generic_3x3_contract()
    contract.invariants[0].selector_id = None
    assertions = artifact_contract.assertions_from_contract(contract)

    assert "grid_cells" not in {item.id for item in assertions}


def test_generic_contract_does_not_invent_2048_defaults():
    contract = artifact_contract.build_contract("做一个待办清单")

    assert contract.app.type == "generic"
    assert contract.initial_state == []
    assert contract.display_samples == []
    assert all(item.id != "inv.tiles.initial" for item in contract.invariants)


def _patch_entry(contract, key: str) -> dict:
    entry = next(item for item in contract.to_payload()["initial_state"] if item["key"] == key)
    return dict(entry)


def test_contract_patch_allows_whitelisted_sections_and_returns_changes():
    contract = _contract_2()
    entry = _patch_entry(contract, "tiles.count")
    entry["value"] = 4
    updated, changes = artifact_contract.apply_contract_patch(
        contract,
        {
            "operations": [
                {"op": "upsert", "section": "initial_state", "key": "tiles.count", "value": entry},
                {
                    "op": "upsert",
                    "section": "selectors",
                    "key": "sel.status",
                    "value": {"component_id": "status", "selector": "#status", "source": "user_explicit"},
                },
                {"op": "remove", "section": "components", "key": "game_over"},
            ]
        },
    )

    assert updated.state_value("tiles.count") == 4
    assert contract.state_value("tiles.count") == 2
    assert updated.selector("sel.status") == "#status"
    assert "game_over" not in {item.id for item in updated.components}
    assert [change["op"] for change in changes] == ["update", "add", "remove"]
    assert all(change["section"] in {"initial_state", "selectors", "components"} for change in changes)


def test_contract_patch_rejects_non_whitelisted_fields():
    contract = _contract_2()
    try:
        artifact_contract.apply_contract_patch(
            contract,
            {"operations": [{"op": "upsert", "section": "initial_state", "key": "tiles.count", "value": {}}], "app": {}},
        )
    except artifact_contract.ContractPatchError as exc:
        assert exc.reason == "forbidden_patch"
    else:  # pragma: no cover
        raise AssertionError("白名单外字段必须拒绝")

    try:
        artifact_contract.apply_contract_patch(
            contract,
            {"operations": [{"op": "upsert", "section": "app", "key": "type", "value": {"type": "x"}}]},
        )
    except artifact_contract.ContractPatchError as exc:
        assert exc.reason == "forbidden_patch"
    else:  # pragma: no cover
        raise AssertionError("非白名单 section 必须拒绝")

    try:
        artifact_contract.apply_contract_patch(
            contract,
            {"operations": [{"op": "upsert", "section": "selectors", "key": "x", "value": {}}], "extra": 1},
        )
    except artifact_contract.ContractPatchError as exc:
        assert exc.reason == "forbidden_patch"
    else:  # pragma: no cover
        raise AssertionError("顶层未知字段必须拒绝")


def test_contract_patch_rejects_invalid_or_incomplete_result():
    contract = _contract_2()
    try:
        artifact_contract.apply_contract_patch(
            contract,
            {
                "operations": [
                    {
                        "op": "upsert",
                        "section": "selectors",
                        "key": "sel.ghost",
                        "value": {"component_id": "ghost", "selector": "#ghost", "source": "user_explicit"},
                    }
                ]
            },
        )
    except artifact_contract.ContractPatchError as exc:
        assert exc.reason == "invalid_contract"
    else:  # pragma: no cover
        raise AssertionError("指向不存在组件的选择器必须拒绝")

    try:
        artifact_contract.apply_contract_patch(
            contract,
            {"operations": [{"op": "remove", "section": "initial_state", "key": "score"}]},
        )
    except artifact_contract.ContractPatchError as exc:
        assert exc.reason == "incomplete_contract"
    else:  # pragma: no cover
        raise AssertionError("删除 2048 必需初始状态必须拒绝")


def test_contract_patch_requires_base_contract():
    try:
        artifact_contract.apply_contract_patch(
            None, {"operations": [{"op": "remove", "section": "components", "key": "x"}]}
        )
    except artifact_contract.ContractPatchError as exc:
        assert exc.reason == "no_base_contract"
    else:  # pragma: no cover
        raise AssertionError("无父契约不能打 patch")
