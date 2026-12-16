"""Phase 18 范围 5：稳定标记、Outline 补丁与分节替换的纯单测。"""
import pytest

from services import artifact_patching as patching


def _html(*sections: str) -> str:
    body = "\n".join(
        f"<!-- atoms:section id={key} -->\n<section>{inner}</section>\n<!-- /atoms:section -->"
        for key, inner in (item.split("|", 1) for item in sections)
    )
    return f"<!DOCTYPE html><html><head></head><body><main>{body}</main></body></html>"


def _outline(*sections: tuple[str, str]) -> dict:
    return {
        "title": "页面",
        "sections": [{"key": key, "name": name, "blocks": []} for key, name in sections],
    }


def test_parse_marked_sections_accepts_valid_blocks():
    sections = patching.parse_marked_sections(_html("hero|<h1>首页</h1>", "list|<ul></ul>"))
    assert [section.key for section in sections] == ["hero", "list"]
    assert "首页" in sections[0].block


@pytest.mark.parametrize(
    "html",
    [
        "<html><body><main><section>无标记</section></main></body></html>",
        "<!-- atoms:section id=hero --><section></section>",
        "<!-- atoms:section id=hero --><section></section><!-- /atoms:section -->"
        "<!-- atoms:section id=hero --><section></section><!-- /atoms:section -->",
        "<!-- atoms:section id=outer --><!-- atoms:section id=inner -->"
        "<section></section><!-- /atoms:section --><!-- /atoms:section -->",
    ],
)
def test_parse_marked_sections_rejects_missing_or_broken_markers(html):
    with pytest.raises(patching.SectionMarkerError):
        patching.parse_marked_sections(html)


def test_ensure_outline_keys_deduplicates_and_keeps_existing_keys():
    outline = {
        "sections": [
            {"name": "Hero"},
            {"name": "Hero"},
            {"key": "custom", "name": "列表"},
        ]
    }
    normalized = patching.ensure_outline_keys(outline)
    assert [section["key"] for section in normalized["sections"]] == [
        "Hero",
        "Hero-2",
        "custom",
    ]


def test_validate_outline_patch_accepts_add_update_remove():
    parent = _outline(("hero", "首页"), ("list", "列表"))
    operations = patching.validate_outline_patch(
        parent,
        {
            "operations": [
                {"op": "update", "key": "hero", "section": {"name": "新首页"}},
                {"op": "add", "key": "footer", "section": {"name": "页脚"}},
                {"op": "remove", "key": "list", "reason": "删除列表"},
            ]
        },
        "删除列表，并更新首页、增加页脚",
    )
    assert [item["op"] for item in operations] == ["update", "add", "remove"]


@pytest.mark.parametrize(
    "operations,requirement,reason",
    [
        ([{"op": "remove", "key": "list"}], "更新首页", "remove_not_explicit"),
        ([{"op": "remove", "key": "missing"}], "删除 missing", "remove_key_missing"),
        ([{"op": "add", "key": "hero", "section": {"name": "重复"}}], "", "add_key_exists"),
        ([{"op": "update", "key": "missing", "section": {"name": "无"}}], "", "update_key_missing"),
        (
            [
                {"op": "update", "key": "hero", "section": {"name": "一"}},
                {"op": "update", "key": "hero", "section": {"name": "二"}},
            ],
            "",
            "duplicate_operation_key",
        ),
    ],
)
def test_validate_outline_patch_rejects_invalid_operations(operations, requirement, reason):
    with pytest.raises(patching.OutlinePatchError, match=reason):
        patching.validate_outline_patch(
            _outline(("hero", "首页"), ("list", "列表")),
            {"operations": operations},
            requirement,
        )


def test_validate_outline_patch_maps_missing_update_key_by_unique_name():
    """模型把 key 写成区块名称时，唯一命中父区块就映射过去并记录映射。"""
    parent = _outline(("hero", "首页"), ("list", "列表"))
    operations = patching.validate_outline_patch(
        parent,
        {
            "operations": [
                {"op": "update", "key": "首页", "section": {"name": "新首页", "blocks": ["标题"]}},
            ]
        },
        "把首页改名",
    )
    assert operations[0]["key"] == "hero"
    assert operations[0]["key_mapping"] == {
        "from": "首页",
        "to": "hero",
        "matched_by": "normalized_key",
    }
    result = patching.apply_outline_patch(parent, operations)
    assert [section["key"] for section in result["sections"]] == ["hero", "list"]
    assert result["sections"][0]["name"] == "新首页"


def test_validate_outline_patch_maps_missing_key_by_section_name():
    """key 改名但 section.name 仍能唯一命中父区块时同样映射，不静默丢弃 update。"""
    parent = _outline(("hero", "首页"), ("list", "列表"))
    operations = patching.validate_outline_patch(
        parent,
        {
            "operations": [
                {"op": "update", "key": "unknown-key", "section": {"name": "列表", "blocks": ["新"]}},
            ]
        },
        "更新列表",
    )
    assert operations[0]["key"] == "list"
    assert operations[0]["key_mapping"]["matched_by"] == "section_name"


def test_validate_outline_patch_keeps_exact_key_untouched():
    parent = _outline(("hero", "首页"), ("list", "列表"))
    operations = patching.validate_outline_patch(
        parent,
        {"operations": [{"op": "update", "key": "hero", "section": {"name": "新首页"}}]},
        "更新首页",
    )
    assert operations[0]["key"] == "hero"
    assert operations[0]["key_mapping"] is None


def test_validate_outline_patch_rejects_ambiguous_missing_key():
    """同一名称命中多个父区块时不猜测，交给路由重试/整页确认。"""
    parent = _outline(("a", "首页"), ("b", "首页"))
    with pytest.raises(patching.OutlinePatchError, match="update_key_missing"):
        patching.validate_outline_patch(
            parent,
            {
                "operations": [
                    {"op": "update", "key": "首页", "section": {"name": "新首页"}},
                ]
            },
            "更新首页",
        )


def test_validate_outline_patch_does_not_convert_update_to_add():
    parent = _outline(("hero", "首页"))
    operations = patching.validate_outline_patch(
        parent,
        {"operations": [{"op": "update", "key": "首页", "section": {"name": "新首页"}}]},
        "更新首页",
    )
    assert operations[0]["op"] == "update"



    parent = _outline(("hero", "首页"), ("list", "列表"), ("footer", "页脚"))
    operations = patching.validate_outline_patch(
        parent,
        {
            "operations": [
                {"op": "update", "key": "hero", "section": {"name": "新首页", "blocks": ["标题"]}},
                {"op": "add", "key": "cta", "section": {"name": "行动"}},
                {"op": "remove", "key": "list"},
            ]
        },
        "删除列表并更新首页、增加行动区",
    )
    result = patching.apply_outline_patch(parent, operations)
    assert [section["key"] for section in result["sections"]] == ["hero", "footer", "cta"]
    assert result["sections"][0]["name"] == "新首页"
    assert result["sections"][1] == parent["sections"][2]


def test_diff_outline_reports_add_update_remove():
    parent = _outline(("hero", "首页"), ("list", "列表"))
    current = _outline(("hero", "新首页"), ("footer", "页脚"))
    operations = patching.diff_outline(parent, current)
    assert {(item["op"], item["key"]) for item in operations} == {
        ("update", "hero"),
        ("add", "footer"),
        ("remove", "list"),
    }


def test_apply_section_patch_updates_adds_and_removes():
    parent = _html("hero|<h1>旧</h1>", "list|<ul></ul>", "footer|<p>页脚</p>")
    fragments = {
        "hero": "<!-- atoms:section id=hero -->\n<section><h1>新</h1></section>\n<!-- /atoms:section -->",
        "cta": "<!-- atoms:section id=cta -->\n<section><button>行动</button></section>\n<!-- /atoms:section -->",
    }
    operations = [
        {"op": "update", "key": "hero"},
        {"op": "add", "key": "cta"},
        {"op": "remove", "key": "list"},
    ]
    result = patching.apply_section_patch(parent, fragments, operations)
    assert "<h1>新</h1>" in result
    assert "atoms:section id=cta" in result
    assert "atoms:section id=list" not in result
    # 未受影响区块逐字保留。
    assert "<!-- atoms:section id=footer -->\n<section><p>页脚</p></section>\n<!-- /atoms:section -->" in result


def test_apply_section_patch_rejects_parent_without_markers():
    with pytest.raises(patching.SectionMarkerError):
        patching.apply_section_patch(
            "<html><body><main><section></section></main></body></html>",
            {},
            [],
        )


def test_apply_section_patch_rejects_fragment_outside_affected_keys():
    parent = _html("hero|<h1>旧</h1>", "footer|<p>页脚</p>")
    fragments = {
        "hero": "<!-- atoms:section id=hero -->\n<section><h1>新</h1></section>\n<!-- /atoms:section -->",
        "footer": "<!-- atoms:section id=footer -->\n<section><p>篡改</p></section>\n<!-- /atoms:section -->",
    }
    with pytest.raises(patching.SectionPatchError, match="unexpected_fragment"):
        patching.apply_section_patch(parent, fragments, [{"op": "update", "key": "hero"}])


def test_parse_section_fragments_rejects_extra_text():
    raw = (
        "说明文字\n<!-- atoms:section id=hero -->\n<section></section>\n"
        "<!-- /atoms:section -->"
    )
    with pytest.raises(patching.SectionPatchError, match="fragment_contains_extra_text"):
        patching.parse_section_fragments(raw)


def test_ensure_section_markers_wraps_top_level_sections():
    legacy = (
        "<html><body><main>"
        '<section id="hero"><h1>首页</h1></section>'
        "<section><h2>列表</h2></section>"
        "</main></body></html>"
    )
    marked = patching.ensure_section_markers(legacy)
    sections = patching.parse_marked_sections(marked)
    assert [section.key for section in sections] == ["hero", "列表"]
    assert "首页" in marked and "列表" in marked


def test_ensure_section_markers_wraps_main_when_no_sections():
    marked = patching.ensure_section_markers(
        "<html><body><main><h1>唯一区块</h1></main></body></html>"
    )
    assert len(patching.parse_marked_sections(marked)) == 1


def test_ensure_section_markers_is_noop_for_valid_markers_and_rejects_unknown():
    original = _html("hero|<h1>首页</h1>")
    assert patching.ensure_section_markers(original) == original
    with pytest.raises(patching.SectionMarkerError):
        patching.ensure_section_markers("<div>无法识别</div>")


def test_apply_section_patch_rejects_dangling_navigation_reference():
    parent = _html("hero|<h1>首页</h1>", "stats|<div id=stats-panel>统计</div>")
    with pytest.raises(patching.SectionPatchError, match="dangling_references:stats"):
        patching.apply_section_patch(
            parent.replace("</main>", '<a href="#stats-panel">统计</a></main>'),
            {},
            [{"op": "remove", "key": "stats", "section": None, "reason": "删除统计"}],
        )


def test_apply_section_patch_allows_removal_when_reference_is_removed_with_block():
    parent = _html(
        "hero|<h1>首页</h1>",
        "stats|<div id=stats-panel><a href=\"#stats-panel\">统计</a></div>",
    )
    result = patching.apply_section_patch(
        parent,
        {},
        [{"op": "remove", "key": "stats", "section": None, "reason": "删除统计"}],
    )
    assert "stats-panel" not in result
    assert "hero" in result


def test_find_dangling_references_ignores_similar_ids():
    html = '<a href="#listing">列表</a><script>getElementById("stats")</script>'
    assert patching.find_dangling_references(html, {"list"}) == set()
    assert patching.find_dangling_references(html, {"stats"}) == {"stats"}


def test_is_unchanged_html_ignores_insignificant_whitespace():
    parent = _html("hero|<h1>首页</h1>", "footer|<p>页脚</p>")
    reindented = parent.replace("<h1>", "<h1>\n  ").replace("</h1>", "\n</h1>")
    assert patching.is_unchanged_html(parent, reindented) is True
    changed = parent.replace("首页", "新首页")
    assert patching.is_unchanged_html(parent, changed) is False


def test_is_unchanged_html_detects_real_text_change():
    assert patching.is_unchanged_html("<p>分数 0</p>", "<p>分数 1</p>") is False


@pytest.mark.parametrize(
    "text",
    [
        "修改布局问题：所有棋子都叠在棋盘的左上角了",
        "修复生成动画：棋子先出现在左上角",
        "棋子与棋盘格没有完全对齐",
        "调整方块之间的间距",
        "the tiles overlap, fix layout",
    ],
)
def test_requires_full_rebuild_recognizes_layout_requests(text):
    assert patching.requires_full_rebuild(text) is True


def test_requires_full_rebuild_keeps_content_requests_in_section_patch():
    assert patching.requires_full_rebuild("把标题改成红色") is False
    assert patching.requires_full_rebuild("新增夜间模式", None) is False
    assert patching.requires_full_rebuild("记录每日饮水量") is False
