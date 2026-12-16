"""验收-单元-01/02/03：断言推导、来源校验与差分判定。"""
import json

import pytest
from pydantic import ValidationError

from schemas.acceptance import AcceptanceAssertion
from services import acceptance_assertions


class ParentVersion:
    """只带验收推导需要的快照/Outline，不依赖数据库。"""

    def __init__(self) -> None:
        self.feature_snapshot = json.dumps(
            {
                "version": 1,
                "source": "outline.features",
                "features": [
                    {"key": "board", "label": "4×4 棋盘", "source": "explicit"},
                    {"key": "score", "label": "分数与最高分 localStorage 持久化", "source": "explicit"},
                    {"key": "tiles", "label": "棋子生成动画", "source": "explicit"},
                    {"key": "restart", "label": "重新开始按钮", "source": "explicit"},
                    {"key": "move", "label": "方向键移动并合成", "source": "interaction"},
                ],
            },
            ensure_ascii=False,
        )
        self.outline_json = json.dumps(
            {
                "title": "2048",
                "sections": [
                    {"key": "score", "name": "计分", "blocks": ["当前分数"]},
                    {"key": "board", "name": "棋盘", "blocks": ["4×4 棋盘"]},
                ],
                "features": ["4×4 棋盘", "分数与最高分 localStorage 持久化"],
                "interactions": ["方向键移动并合成"],
            },
            ensure_ascii=False,
        )


def test_2048_initial_state_derives_four_executable_assertions():
    assertions = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏", parent_version=ParentVersion()
    )

    assert [item.id for item in assertions] == [
        "tiles_initial",
        "score_initial",
        "tiles_move_within_board",
        "restart_resets",
    ]
    assert {item.primitive for item in assertions} == {
        "initial_state",
        "post_interaction",
    }
    second = assertions[1]
    assert second.expectation.checks[0].selector == "#score"
    assert second.expectation.checks[0].equals == 0
    restart = assertions[3]
    assert restart.expectation.steps[0].type == "click"
    assert restart.expectation.steps[0].selector == "#restart"
    assert all(item.source_quote for item in assertions)
    assert len(assertions) <= acceptance_assertions.MAX_ASSERTIONS


def test_score_target_is_reflected_in_initial_and_restart():
    assertions = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏",
        revision_note="把分数显示改成 100 分",
        parent_version=ParentVersion(),
    )

    assert len(assertions) == 5
    by_id = {item.id: item for item in assertions}
    assert by_id["score_initial"].expectation.checks[0].equals == 100
    assert by_id["score_expected"].expectation.checks[0].equals == 100
    assert by_id["restart_resets"].expectation.checks[1].equals == 100
    assert by_id["score_expected"].source_quote == "把分数显示改成 100 分"


def test_style_only_change_derives_no_assertion():
    assertions = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏",
        revision_note="把标题改成红色",
        parent_version=ParentVersion(),
    )
    assert assertions == []


def test_model_completion_rejects_unknown_primitive_and_untraceable_quote():
    raw = [
        {
            "id": "m1",
            "source_quote": "棋子",
            "primitive": "count",
            "target": ".tile",
            "expectation": {"checks": [{"kind": "count", "selector": ".tile", "equals": 2}]},
        },
        {
            "id": "m2",
            "source_quote": "棋子",
            "primitive": "pixel_diff",
            "target": ".tile",
            "expectation": {"checks": [{"kind": "count", "selector": ".tile", "equals": 2}]},
        },
        {
            "id": "m3",
            "source_quote": "这句话不在来源里",
            "primitive": "count",
            "target": ".tile",
            "expectation": {"checks": [{"kind": "count", "selector": ".tile", "equals": 2}]},
        },
        {
            "id": "m4",
            "source_quote": "棋子",
            "primitive": "count",
            "target": ".tile",
            "expectation": {"checks": [{"kind": "count", "selector": ".tile", "equals": 2}]},
            "unknown": True,
        },
    ]
    normalized = acceptance_assertions.normalize_model_assertions(
        raw, requirement="做一个 2048 游戏", parent_version=ParentVersion()
    )
    assert [item.id for item in normalized] == ["m1"]


def test_model_completion_caps_at_five_and_dedupes():
    raw = [
        {
            "id": f"m{index}",
            "source_quote": "棋子",
            "primitive": "count",
            "target": ".tile",
            "expectation": {"checks": [{"kind": "count", "selector": ".tile", "equals": index + 1}]},
        }
        for index in range(6)
    ]
    raw.append(dict(raw[0], id="duplicate"))
    normalized = acceptance_assertions.normalize_model_assertions(
        raw, requirement="做一个 2048 游戏", parent_version=ParentVersion()
    )
    assert len(normalized) == acceptance_assertions.MAX_ASSERTIONS


def test_model_completion_strict_limit_discards_whole_output():
    raw = [
        {
            "id": f"m{index}",
            "source_quote": "棋子",
            "primitive": "count",
            "target": ".tile",
            "expectation": {"checks": [{"kind": "count", "selector": ".tile", "equals": 1}]},
        }
        for index in range(6)
    ]
    normalized = acceptance_assertions.normalize_model_assertions(
        raw,
        requirement="做一个 2048 游戏",
        parent_version=ParentVersion(),
        strict_limit=True,
    )
    assert normalized == []


def test_assertion_schema_rejects_invalid_primitive_contract():
    with pytest.raises(ValidationError):
        AcceptanceAssertion.model_validate(
            {
                "id": "bad1",
                "source_quote": "棋子",
                "primitive": "post_interaction",
                "target": ".tile",
                "expectation": {"checks": [{"kind": "count", "selector": ".tile", "equals": 2}]},
            }
        )
    with pytest.raises(ValidationError):
        AcceptanceAssertion.model_validate(
            {
                "id": "bad2",
                "source_quote": "棋子",
                "primitive": "persistence",
                "target": "#score",
                "expectation": {"checks": [{"kind": "number", "selector": "#score", "equals": 1}]},
            }
        )


def test_classify_splits_changed_assertions_into_new_and_regression():
    parent = ParentVersion()
    initial = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏", parent_version=parent
    )
    changed = acceptance_assertions.derive_assertions(
        requirement="做一个 2048 游戏",
        revision_note="把分数显示改成 100 分",
        parent_version=parent,
    )
    fresh, regression = acceptance_assertions.classify_assertions(changed, initial)

    assert {item.id for item in fresh} == {"score_initial", "score_expected", "restart_resets"}
    assert {item.id for item in regression} == {"tiles_initial", "tiles_move_within_board"}
    assert all(item.origin == "regression" for item in regression)


def test_differential_requires_parent_fail_and_child_pass():
    assert acceptance_assertions.differential_verdict(
        parent_passed=False, child_passed=True
    ) == (True, None)
    assert acceptance_assertions.differential_verdict(
        parent_passed=True, child_passed=True
    ) == (False, "no_differentiation")
    assert acceptance_assertions.differential_verdict(
        parent_passed=False, child_passed=False
    ) == (False, "child_failed")
    assert acceptance_assertions.differential_verdict(
        parent_passed=None, child_passed=True
    ) == (False, "parent_unverified")
