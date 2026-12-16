"""Phase 20 单元：修复定位、多块消歧、补丁解析/应用、结构校验与轮次上限。"""
import pytest

from schemas.acceptance import AcceptanceRepairPatch, AcceptanceResult
from services import acceptance_repair, studio_ai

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

HTML_TWO_SECTIONS = """<!DOCTYPE html><html><head><style>
.board { width: 320px; height: 320px; }
</style></head><body>
<!-- atoms:section id=panel -->
<section><p id="count">0</p><button id="add">加一</button></section>
<!-- /atoms:section -->
<!-- atoms:section id=footer -->
<footer><p id="tip">页脚</p></footer>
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
    assert plan.block_index == 0
    assert "<script" in HTML and "getElementById" in plan.parent_block


def test_plan_prefers_style_for_geometry_failure():
    plan = acceptance_repair.plan_repair(HTML, [_failed("geometry", "#count")])

    assert plan.target == acceptance_repair.TARGET_STYLE
    assert plan.reason == "geometry_failed"
    assert plan.directed is True
    assert ".board" in plan.parent_block


def test_plan_locates_marked_section_for_text_failure():
    plan = acceptance_repair.plan_repair(HTML, [_failed("text_value", "#count")])

    assert plan.target == acceptance_repair.TARGET_SECTION
    assert plan.reason == "section_failed"
    assert plan.section_key == "panel"
    assert plan.directed is True
    assert '<p id="count">0</p>' in plan.parent_block
    assert "atoms:section" not in plan.parent_block


def test_plan_falls_back_to_page_when_selector_is_unknown():
    plan = acceptance_repair.plan_repair(HTML, [_failed("text_value", "#missing")])

    assert plan.target == acceptance_repair.TARGET_PAGE
    assert plan.reason == "section_unavailable:section_not_found"
    assert plan.directed is False
    assert "target" in plan.to_dict()


def test_plan_disambiguates_multiple_scripts_by_selector():
    two_scripts = HTML.replace(
        "</body>",
        "<script>console.log('second')</script></body>",
    )
    plan = acceptance_repair.plan_repair(two_scripts, [_failed("persistence", "#count")])

    assert plan.target == acceptance_repair.TARGET_SCRIPT
    assert plan.directed is True
    assert plan.block_index == 0
    assert "getElementById" in plan.parent_block
    assert "console.log" not in plan.parent_block


def test_plan_falls_back_when_multiple_scripts_are_ambiguous_or_external():
    ambiguous = HTML.replace(
        "</body>",
        "<script>document.getElementById('count').textContent = '0';</script></body>",
    )
    plan = acceptance_repair.plan_repair(ambiguous, [_failed("persistence", "#count")])
    assert plan.target == acceptance_repair.TARGET_PAGE
    assert plan.reason == "script_unavailable:block_ambiguous"
    assert plan.block_reason == acceptance_repair.REASON_BLOCK_AMBIGUOUS

    external = HTML.replace(
        "</body>", '<script src="https://example.com/app.js"></script></body>'
    )
    external_plan = acceptance_repair.plan_repair(
        external, [_failed("persistence", "#count")]
    )
    assert external_plan.target == acceptance_repair.TARGET_PAGE
    assert external_plan.reason == "script_unavailable:script_external"


def test_plan_disambiguates_multiple_styles_by_selector():
    two_styles = HTML.replace(
        "</head>",
        "<style>.footer { display: none; }</style></head>",
    )
    plan = acceptance_repair.plan_repair(two_styles, [_failed("geometry", ".board")])

    assert plan.target == acceptance_repair.TARGET_STYLE
    assert plan.directed is True
    assert plan.block_index == 0
    assert ".board" in plan.parent_block
    assert ".footer" not in plan.parent_block


def test_plan_payload_excludes_html_and_keeps_minimal_evidence():
    plan = acceptance_repair.plan_repair(HTML, [_failed("post_interaction", "#add")])
    payload = plan.to_dict()

    assert payload["target"] == "script"
    assert payload["block_index"] == 0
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
        acceptance_repair.parse_patch(
            '{"target": "style", "content": "x", "section_key": "panel"}',
            acceptance_repair.TARGET_STYLE,
        )
    with pytest.raises(acceptance_repair.RepairPatchError):
        acceptance_repair.parse_patch("不是 JSON", acceptance_repair.TARGET_SCRIPT)


def test_parse_section_patch_requires_matching_key_and_rejects_breakout():
    plan = acceptance_repair.plan_repair(HTML_TWO_SECTIONS, [_failed("text_value", "#count")])
    assert plan.section_key == "panel"

    patch = acceptance_repair.parse_patch(
        '{"target": "section", "section_key": "panel", "content": "<section>ok</section>"}',
        acceptance_repair.TARGET_SECTION,
        plan,
    )
    assert patch.content == "<section>ok</section>"

    with pytest.raises(acceptance_repair.RepairPatchError) as wrong:
        acceptance_repair.parse_patch(
            '{"target": "section", "section_key": "footer", "content": "<section>ok</section>"}',
            acceptance_repair.TARGET_SECTION,
            plan,
        )
    assert acceptance_repair.REASON_SECTION_KEY_MISMATCH in str(wrong.value)

    with pytest.raises(acceptance_repair.RepairPatchError):
        acceptance_repair.parse_patch(
            '{"target": "section", "section_key": "panel", "content": "<!-- /atoms:section -->"}',
            acceptance_repair.TARGET_SECTION,
            plan,
        )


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


def test_apply_section_patch_changes_only_target_inner_and_keeps_unaffected():
    plan = acceptance_repair.plan_repair(
        HTML_TWO_SECTIONS, [_failed("text_value", "#count")]
    )
    patch = acceptance_repair.parse_patch(
        '{"target": "section", "section_key": "panel", "content": '
        '"<section><p id=\\"count\\">1</p><button id=\\"add\\">加一</button></section>"}',
        acceptance_repair.TARGET_SECTION,
        plan,
    )
    result = acceptance_repair.apply_patch(HTML_TWO_SECTIONS, patch, plan)

    assert '<p id="count">1</p>' in result
    assert '<p id="count">0</p>' not in result
    assert '<footer><p id="tip">页脚</p></footer>' in result
    assert result.count("<!-- atoms:section") == 2
    assert ".board { width: 320px; height: 320px; }" in result
    assert "getElementById('add')" in result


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


def test_apply_section_patch_rejects_unchanged_and_structure_change():
    plan = acceptance_repair.plan_repair(
        HTML_TWO_SECTIONS, [_failed("text_value", "#count")]
    )
    unchanged = AcceptanceRepairPatch(
        target="section",
        section_key="panel",
        content='<section><p id="count">0</p><button id="add">加一</button></section>',
    )
    with pytest.raises(acceptance_repair.RepairApplyError) as error:
        acceptance_repair.apply_patch(HTML_TWO_SECTIONS, unchanged, plan)
    assert acceptance_repair.REASON_SECTION_UNCHANGED in str(error.value)

    broken = AcceptanceRepairPatch(
        target="section",
        section_key="panel",
        content="<!-- /atoms:section --><!-- atoms:section id=evil -->",
    )
    with pytest.raises(acceptance_repair.RepairApplyError):
        acceptance_repair.apply_patch(HTML_TWO_SECTIONS, broken, plan)


def test_apply_patch_rejects_block_changed_after_planning():
    two_scripts = HTML.replace(
        "</body>",
        "<script>console.log('second')</script></body>",
    )
    plan = acceptance_repair.plan_repair(two_scripts, [_failed("persistence", "#count")])
    changed = two_scripts.replace("getElementById('add')", "getElementById('other')")
    patch = AcceptanceRepairPatch(target="script", content="console.log('fixed');")

    with pytest.raises(acceptance_repair.RepairApplyError) as error:
        acceptance_repair.apply_patch(changed, patch, plan)
    assert acceptance_repair.REASON_BLOCK_CHANGED in str(error.value)


def test_repair_rounds_is_capped_and_can_be_disabled(monkeypatch):
    monkeypatch.delenv("STUDIO_ACCEPTANCE_REPAIR_ROUNDS", raising=False)
    assert acceptance_repair.repair_rounds() == 2
    monkeypatch.setenv("STUDIO_ACCEPTANCE_REPAIR_ROUNDS", "0")
    assert acceptance_repair.repair_rounds() == 0
    monkeypatch.setenv("STUDIO_ACCEPTANCE_REPAIR_ROUNDS", "9")
    assert acceptance_repair.repair_rounds() == 2


@pytest.mark.asyncio
async def test_real_provider_entry_uses_section_plan_and_schema(monkeypatch):
    plan = acceptance_repair.plan_repair(
        HTML_TWO_SECTIONS, [_failed("text_value", "#count")]
    )
    captured = {}

    async def fake_gentxt(system, user, **kwargs):
        captured["system"] = system
        captured["user"] = user
        captured["kwargs"] = kwargs
        return {
            "target": "section",
            "section_key": "panel",
            "content": '<section><p id="count">1</p></section>',
        }

    monkeypatch.setattr(studio_ai, "_gentxt_json", fake_gentxt)
    payload = await studio_ai.generate_repair_patch(
        "把当前计数改成一",
        target=plan.target,
        failed=plan.failed_evidence,
        parent_block=plan.parent_block,
        allowed_scope=plan.allowed_scope,
        plan_reason=plan.reason,
        selectors=plan.selectors,
        section_key=plan.section_key,
        block_index=plan.block_index,
        block_id=plan.block_id or "",
        revision_note="把当前计数改成一",
    )

    assert "panel" in captured["user"]
    assert "section_failed" in captured["user"]
    assert "#count" in captured["user"]
    assert "section_key" in captured["kwargs"]["required"]
    patch = acceptance_repair.parse_patch(payload, plan.target, plan)
    assert patch.section_key == "panel"
    assert '<p id="count">1</p>' in patch.content
