"""Phase 18 批次 3：ChangeContext 分层、预算与裁剪顺序单测。"""
from services.change_context import (
    LAYER_BUDGETS,
    LAYER_LABELS,
    STAGE_BUDGETS,
    TRIM_ORDER,
    build_change_context,
)

HTML = """
<!DOCTYPE html><html><body>
<section id="water"><h2>每日饮水</h2><p>今天已喝 1200ml</p></section>
<section id="stats"><h2>统计</h2><p>本周平均 1500ml</p></section>
<section id="settings"><h2>设置</h2><p>目标 2000ml</p></section>
</body></html>
"""

OUTLINE = {
    "title": "饮水记录",
    "sections": [{"name": "饮水记录", "blocks": ["列表", "新增"]}],
    "interactions": ["新增记录后列表立即更新"],
    "seed_data": ["08:00 300ml"],
}


def _artifact_context(**overrides):
    kwargs = {
        "stage": "artifact",
        "requirement": "新增本周统计，同时保留每日饮水记录",
        "project_name": "测试项目",
        "plan": {"summary": "保留饮水记录并增加统计", "steps": [{"title": "改界面", "detail": "增加统计区"}]},
        "outline": OUTLINE,
        "parent_html": HTML,
        "project_context_text": "工作区说明：使用中文界面。",
        "tools_context_text": "只读工具：项目文件列表。",
    }
    kwargs.update(overrides)
    return build_change_context(**kwargs)


def test_artifact_context_contains_all_layers_and_manifest():
    built = _artifact_context()

    assert [layer.key for layer in built.layers] == ["L0", "L1", "L2", "L3"]
    assert built.manifest["requirement_included"] is True
    assert built.manifest["stage"] == "artifact"
    assert built.manifest["stage_budget"] == STAGE_BUDGETS["artifact"]
    assert built.manifest["trim_order"] == list(TRIM_ORDER)
    assert len(built.manifest["layers"]) == 4
    assert "每日饮水" in built.text
    assert "工作区说明" in built.text
    assert "只读工具" in built.text
    assert built.manifest["total_estimated_tokens"] <= STAGE_BUDGETS["artifact"]

    manifest_layers = {item["layer"]: item for item in built.manifest["layers"]}
    assert manifest_layers["L0"]["items"][0]["key"] == "requirement"
    assert manifest_layers["L0"]["items"][0]["included"] is True
    assert manifest_layers["L2"]["included"] is True
    assert manifest_layers["L2"]["items"]


def test_trim_order_drops_l3_before_l1_and_l2():
    built = _artifact_context(
        project_context_text="项目上下文：" + "背景" * 3000,
        tools_context_text="工具上下文：" + "工具" * 2000,
        parent_html="<html><body>" + "<section id='large'><p>" + "父页面" * 4000 + "</p></section></body></html>",
    )

    layers = {layer.key: layer for layer in built.layers}
    assert layers["L3"].truncated is True
    assert built.manifest["requirement_included"] is True
    assert "L3" in built.manifest["trimmed_layers"]
    assert "需求" in built.text
    assert built.manifest["total_estimated_tokens"] <= STAGE_BUDGETS["artifact"]


def test_requirement_is_never_dropped_even_when_l0_overflows():
    requirement = "必须保留本次需求：" + "关键需求" * 3000
    built = _artifact_context(requirement=requirement)

    l0 = next(layer for layer in built.manifest["layers"] if layer["layer"] == "L0")
    requirement_item = next(item for item in l0["items"] if item["key"] == "requirement")
    assert requirement_item["included"] is True
    assert requirement_item["trimmed"] is False
    assert built.manifest["requirement_included"] is True
    assert "关键需求" in built.text


def test_plan_outline_artifact_have_distinct_budgets():
    assert STAGE_BUDGETS["plan"] < STAGE_BUDGETS["outline"] <= STAGE_BUDGETS["artifact"]
    assert LAYER_BUDGETS["plan"]["L2"] < LAYER_BUDGETS["artifact"]["L2"]
    assert LAYER_BUDGETS["outline"]["L3"] == LAYER_BUDGETS["artifact"]["L3"]
    assert LAYER_LABELS["L0"] == "本次变更（必保）"


def test_empty_parent_and_empty_project_context_are_safe():
    built = build_change_context(
        stage="plan",
        requirement="做一个新页面",
        plan=None,
        outline=None,
        parent_html=None,
        project_context_text="",
        tools_context_text="",
    )
    assert built.manifest["requirement_included"] is True
    layers = {layer["layer"]: layer for layer in built.manifest["layers"]}
    assert layers["L1"]["included"] is False
    assert layers["L2"]["included"] is False
    assert layers["L3"]["included"] is False


MARKED_HTML = """
<!DOCTYPE html><html><body><main>
<!-- atoms:section id=score -->
<section><h2>计分</h2><p>最高分 localStorage best2048</p></section>
<!-- /atoms:section -->
<!-- atoms:section id=board -->
<section><h2>棋盘</h2><div>棋子与棋盘格对齐说明 SIZE=4</div></section>
<!-- /atoms:section -->
<!-- atoms:section id=tiles -->
<section><h2>棋子动画</h2><div>生成动画先出现在左上角</div></section>
<!-- /atoms:section -->
</main></body></html>
"""


def test_parent_sections_are_split_by_atoms_markers():
    built = build_change_context(
        stage="artifact",
        requirement="修复棋子生成动画：不要在左上角出现",
        outline=None,
        parent_html=MARKED_HTML,
    )
    layer = next(item for item in built.layers if item.key == "L2")
    labels = [item.label for item in layer.items]
    assert labels == ["score", "board", "tiles"]
    # 需求关键词命中的区块排在最前，并带有稳定标记原文。
    assert layer.text.startswith("[tiles]")
    assert "atoms:section id=tiles" in layer.text


def test_parent_contract_is_mandatory_and_never_trimmed():
    requirement = "只改动画：" + "补充说明" * 2000
    built = build_change_context(
        stage="artifact",
        requirement=requirement,
        plan={"summary": "计划", "steps": [{"title": "步骤", "detail": ""}]},
        outline={"title": "2048", "sections": [{"name": "棋盘"}], "interactions": []},
        feature_contract=["4×4 棋盘", "最高分 localStorage 持久化", "重新开始按钮"],
    )
    l0 = next(layer for layer in built.manifest["layers"] if layer["layer"] == "L0")
    contract = next(item for item in l0["items"] if item["key"] == "parent_contract")
    assert contract["included"] is True
    assert contract["trimmed"] is False
    assert "最高分 localStorage 持久化" in built.text
    assert "必须保留的旧功能" in built.text
