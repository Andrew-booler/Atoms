"""Phase 20 第一批单元：修复定位、补丁解析/应用、结构校验与轮次上限。"""
import pytest

from schemas.acceptance import AcceptanceRepairPatch, AcceptanceResult
from services import acceptance_repair

HTML = """<!DOCTYPE html><html><head><style>
.board { width: 320px; height: 320px; }
</style></head><body>
<!-- atoms:section id=panel -->
<section><p id="count">0</p><button id="add">加一</button></section>
<!-- /atoms:section -->
<script>
document.getElementById('add').onclick = function () { document.getElementById('count').textContent = '1'; };
</script>
</body></html>"""


def _failed(primitive: str, selector: str, assertion_id: str = "a1") -> AcceptanceResult:
    return AcceptanceResult(
        assertion_id=assertion_id,
        primitive=primitive,
        passed=False,
        selector=selector,
        expected="expected",
        actual="actual",
        error="mismatch",
    )


def test_plan_prefers_script_for_behavior_failure():
    plan = acceptance_repair.plan_repair(HTML, [_failed("post_interaction", "#add")])

    assert plan.target == acceptance_repair.TARGET_SCRIPT
    assert plan.reason == "behavior_failed"
    assert plan.directed is True
    assert plan.failed_assertion_ids == ["a1"]
    assert plan.selectors == ["#add"]
    assert "<script" in HTML and "getElementById" in plan.parent_block


def test_plan_prefers_style_for_geometry_failure():
    plan = acceptance_repair.plan_repair(HTML, [_failed("geometry", "#count")])

    assert plan.target == acceptance_repair.TARGET_STYLE
    assert plan.reason == "geometry_failed"
    assert plan.directed is True
    assert ".board" in plan.parent_block


def test_plan_locates_marked_section_but_requires_full_rebuild():
    plan = acceptance_repair.plan_repair(HTML, [_failed("text_value", "#count")])

    assert plan.target == acceptance_repair.TARGET_SECTION
    assert plan.reason == acceptance_repair.REASON_SECTION_REQUIRES_REBUILD
    assert plan.section_key == "panel"
    assert plan.directed is False


def test_plan_falls_back_to_page_when_selector_is_unknown():
    plan = acceptance_repair.plan_repair(HTML, [_failed("text_value", "#missing")])

    assert plan.target == acceptance_repair.TARGET_PAGE
    assert plan.reason == acceptance_repair.REASON_NO_DIRECTED_TARGET
    assert plan.directed is False
    assert "target" in plan.to_dict()


def test_plan_falls_back_when_script_block_is_ambiguous_or_missing():
    two_scripts = HTML.replace(
        "</body>", "<script>console.log('second')</script></body>"
    )
    plan = acceptance_repair.plan_repair(two_scripts, [_failed("persistence", "#count")])
    assert plan.target == acceptance_repair.TARGET_PAGE
    assert plan.reason == "script_unavailable:block_not_unique"
    assert plan.block_reason == acceptance_repair.REASON_BLOCK_NOT_UNIQUE

    no_style = HTML.replace(
        "<style>\n.board { width: 320px; height: 320px; }\n</style>", ""
    )
    style_plan = acceptance_repair.plan_repair(
        no_style, [_failed("geometry", "#count")]
    )
    assert style_plan.target == acceptance_repair.TARGET_PAGE
    assert style_plan.reason == "style_unavailable:block_missing"


def test_plan_payload_excludes_html_and_keeps_minimal_evidence():
    plan = acceptance_repair.plan_repair(HTML, [_failed("post_interaction", "#add")])
    payload = plan.to_dict()

    assert payload["target"] == "script"
    assert payload["failed_evidence"][0]["id"] == "a1"
    assert payload["failed_evidence"][0]["selector"] == "#add"
    serialized = str(payload)
    assert "getElementById" not in serialized
    assert "<body" not in serialized
    assert 'class="board"' not in serialized


def test_parse_patch_accepts_json_and_rejects_invalid_payloads():
    patch = acceptance_repair.parse_patch(
        '```json\n{"target": "script", "content": "console.log(1)"}\n```',
        acceptance_repair.TARGET_SCRIPT,
    )
    assert patch.content == "console.log(1)"

    with pytest.raises(acceptance_repair.RepairPatchError):
        acceptance_repair.parse_patch(
            '{"target": "style", "content": "body{}"}',
            acceptance_repair.TARGET_SCRIPT,
        )
    with pytest.raises(acceptance_repair.RepairPatchError):
        acceptance_repair.parse_patch(
            '{"target": "script", "content": ""}', acceptance_repair.TARGET_SCRIPT
        )
    with pytest.raises(acceptance_repair.RepairPatchError):
        acceptance_repair.parse_patch(
            '{"target": "script", "content": "</script><div>x</div>"}',
            acceptance_repair.TARGET_SCRIPT,
        )
    with pytest.raises(acceptance_repair.RepairPatchError):
        acceptance_repair.parse_patch(
            '{"target": "script", "content": "x", "extra": 1}',
            acceptance_repair.TARGET_SCRIPT,
        )
    with pytest.raises(acceptance_repair.RepairPatchError):
        acceptance_repair.parse_patch("不是 JSON", acceptance_repair.TARGET_SCRIPT)


def test_apply_script_patch_changes_only_script_block():
    patch = AcceptanceRepairPatch(
        target="script", content="console.log('fixed');"
    )
    result = acceptance_repair.apply_patch(HTML, patch)

    assert "console.log('fixed');" in result
    assert "getElementById('add')" not in result
    # 样式、区块标记与正文必须原样保留。
    assert ".board { width: 320px; height: 320px; }" in result
    assert "<!-- atoms:section id=panel -->" in result
    assert '<p id="count">0</p>' in result


def test_apply_style_patch_changes_only_style_block():
    patch = AcceptanceRepairPatch(target="style", content=".board { width: 100%; }")
    result = acceptance_repair.apply_patch(HTML, patch)

    assert ".board { width: 100%; }" in result
    assert "getElementById('add')" in result
    assert '<p id="count">0</p>' in result


def test_apply_patch_rejects_unchanged_and_marker_breakage():
    with pytest.raises(acceptance_repair.RepairApplyError) as unchanged:
        acceptance_repair.apply_patch(
            HTML,
            AcceptanceRepairPatch(
                target="script",
                content="\ndocument.getElementById('add').onclick = function () { "
                "document.getElementById('count').textContent = '1'; };\n",
            ),
        )
    assert acceptance_repair.REASON_PATCH_UNCHANGED in str(unchanged.value)

    with pytest.raises(acceptance_repair.RepairApplyError) as broken:
        acceptance_repair.apply_patch(
            HTML,
            AcceptanceRepairPatch(target="style", content="<!-- /atoms:section -->"),
        )
    assert "section_structure" in str(broken.value)


def test_repair_rounds_is_capped_and_can_be_disabled(monkeypatch):
    monkeypatch.delenv("STUDIO_ACCEPTANCE_REPAIR_ROUNDS", raising=False)
    assert acceptance_repair.repair_rounds() == 2
    monkeypatch.setenv("STUDIO_ACCEPTANCE_REPAIR_ROUNDS", "0")
    assert acceptance_repair.repair_rounds() == 0
    monkeypatch.setenv("STUDIO_ACCEPTANCE_REPAIR_ROUNDS", "9")
    assert acceptance_repair.repair_rounds() == 2
