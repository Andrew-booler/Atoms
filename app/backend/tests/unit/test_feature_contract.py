"""Phase 18 范围 6：功能契约快照、diff 与覆盖检查的确定性单测。"""
import json
from types import SimpleNamespace

from services import feature_contract as fc


def _outline(**overrides):
    data = {
        "title": "饮水",
        "sections": [
            {"key": "hero", "name": "首页", "blocks": []},
            {"key": "list", "name": "今日记录", "blocks": []},
        ],
        "features": ["记录饮水量", "撤销最后一杯"],
        "interactions": ["点击杯量按钮累加"],
        "seed_data": [],
    }
    data.update(overrides)
    return data


def test_build_snapshot_unions_explicit_features_and_sections():
    snapshot = fc.build_snapshot(_outline())
    labels = [item["label"] for item in snapshot["features"]]
    assert snapshot["source"] == "outline.features"
    assert snapshot["version"] == fc.SNAPSHOT_VERSION
    assert "记录饮水量" in labels
    assert "首页" in labels
    assert "今日记录" in labels
    assert "交互：点击杯量按钮累加" in labels
    assert all(item["key"] for item in snapshot["features"])


def test_build_snapshot_dedupes_same_label_and_derives_without_features():
    snapshot = fc.build_snapshot(
        {
            "title": "看板",
            "sections": [{"name": "看板列"}, {"name": "看板列"}],
            "interactions": [],
        }
    )
    labels = [item["label"] for item in snapshot["features"]]
    assert snapshot["source"] == "derived"
    assert labels.count("看板列") == 1


def test_build_snapshot_handles_missing_outline():
    snapshot = fc.build_snapshot(None)
    assert snapshot["features"] == []


def test_build_snapshot_merges_contract_features_as_version_snapshot():
    """N1：快照清单同时收契约 features，并记录 contract_id。"""
    contract = SimpleNamespace(
        contract_id="contract-abc",
        features=[
            SimpleNamespace(id="f.move", statement="方向键移动棋子"),
            SimpleNamespace(id="f.restart", statement="重新开始回到初始状态"),
        ],
    )
    snapshot = fc.build_snapshot(_outline(), contract)
    labels = [item["label"] for item in snapshot["features"]]
    contract_items = [item for item in snapshot["features"] if item["source"] == "contract"]
    assert "方向键移动棋子" in labels
    assert "重新开始回到初始状态" in labels
    assert {item["key"] for item in contract_items} == {
        "contract:f.move",
        "contract:f.restart",
    }
    assert snapshot["contract_id"] == "contract-abc"


def test_snapshot_from_version_falls_back_to_outline_and_contract():
    outline = _outline()
    outline["contract"] = {
        "contract_id": "contract-old",
        "features": [{"id": "f.export", "statement": "导出报表"}],
    }
    version = SimpleNamespace(feature_snapshot=None, outline_json=json.dumps(outline, ensure_ascii=False))

    snapshot = fc.snapshot_from_version(version)

    labels = [item["label"] for item in snapshot["features"]]
    assert "导出报表" in labels
    assert snapshot["contract_id"] == "contract-old"
    assert snapshot["source"] == "outline.features"


def test_snapshot_from_version_prefers_saved_snapshot_then_outline():
    saved = {"version": 1, "source": "outline.features", "features": [{"key": "a", "label": "A"}]}
    version = SimpleNamespace(feature_snapshot=json.dumps(saved), outline_json=None)
    assert fc.snapshot_from_version(version) == saved

    legacy = SimpleNamespace(
        feature_snapshot=None,
        outline_json=json.dumps({"title": "旧", "sections": [{"name": "旧区块"}]}, ensure_ascii=False),
    )
    derived = fc.snapshot_from_version(legacy)
    assert derived["features"][0]["label"] == "旧区块"

    empty = SimpleNamespace(feature_snapshot=None, outline_json=None)
    assert fc.snapshot_from_version(empty) is None


def test_diff_features_reports_added_removed_kept_and_renamed():
    parent = {
        "features": [
            {"key": "hero", "label": "首页"},
            {"key": "list", "label": "今日记录"},
            {"key": "stats", "label": "统计"},
        ]
    }
    current = {
        "features": [
            {"key": "hero", "label": "新首页"},
            {"key": "list", "label": "今日记录"},
            {"key": "export", "label": "导出"},
        ]
    }
    diff = fc.diff_features(parent, current)
    assert [item["key"] for item in diff["added"]] == ["export"]
    assert [item["key"] for item in diff["removed"]] == ["stats"]
    assert [item["key"] for item in diff["kept"]] == ["hero", "list"]
    assert diff["renamed"] == [{"key": "hero", "from": "首页", "to": "新首页"}]


def test_coverage_explains_explicit_removal_and_still_present():
    parent = fc.build_snapshot(_outline())
    removed = {
        "title": "饮水",
        "sections": [{"key": "hero", "name": "新首页", "blocks": []}],
        "features": ["记录饮水量", "撤销最后一杯"],
        "interactions": ["点击杯量按钮累加"],
    }
    coverage = fc.check_coverage(
        parent,
        fc.build_snapshot(removed),
        requirement="把首页改名并删除今日记录",
        revision_note="删除今日记录",
    )
    reasons = {item["label"]: item["reason"] for item in coverage["explained_removals"]}
    assert coverage["unexplained_removals"] == []
    assert coverage["action"] == "pass"
    assert reasons["今日记录"] == "requirement_explicit"
    # 同 key 仅改名不算移除，记录在 renamed 里。
    assert coverage["renamed"] == [{"key": "hero", "from": "首页", "to": "新首页"}]


def test_coverage_treats_renamed_section_without_key_as_still_present():
    parent = fc.build_snapshot({"title": "饮水", "sections": [{"name": "首页"}], "interactions": []})
    current = fc.build_snapshot({"title": "饮水", "sections": [{"name": "新首页"}], "interactions": []})
    coverage = fc.check_coverage(parent, current, requirement="调整首页样式")
    assert coverage["unexplained_removals"] == []
    assert coverage["removed"] == []
    assert coverage["renamed"] == [{"key": "新首页", "from": "首页", "to": "新首页"}]
    assert coverage["action"] == "pass"


def test_coverage_flags_silent_removal_and_warns():
    parent = fc.build_snapshot(_outline())
    current = fc.build_snapshot(
        {
            "title": "饮水",
            "sections": [{"key": "hero", "name": "首页", "blocks": []}],
            "features": ["记录饮水量"],
            "interactions": [],
        }
    )
    coverage = fc.check_coverage(parent, current, requirement="新增夜间模式")
    assert coverage["action"] == "needs_confirmation"
    labels = [item["label"] for item in coverage["unexplained_removals"]]
    assert "今日记录" in labels
    assert "撤销最后一杯" in labels
    warning = fc.warning_text(coverage)
    assert "未在需求中明确说明" in warning
    assert "今日记录" in warning


def test_apply_confirmation_sets_intended_and_unavailable():
    parent = fc.build_snapshot(_outline())
    current = fc.build_snapshot({"title": "饮水", "sections": [{"key": "hero", "name": "首页"}]})
    coverage = fc.check_coverage(parent, current, requirement="新增夜间模式")
    assert coverage["action"] == "needs_confirmation"

    fc.apply_confirmation(coverage, {"removal_intended": True, "reason": "需求替换了记录区", "model": "m"})
    assert coverage["action"] == "confirmed"
    assert coverage["confirmation"]["decision"] == "intended"
    assert fc.warning_text(coverage) == ""

    pending = fc.check_coverage(parent, current, requirement="新增夜间模式")
    fc.apply_confirmation(pending, None)
    assert pending["action"] == "flagged"
    assert pending["confirmation"]["decision"] == "unavailable"
    assert "待确认" in fc.warning_text(pending)


def test_apply_confirmation_keeps_pass_without_removal():
    coverage = {"unexplained_removals": [], "action": "pass", "confirmation": None}
    assert fc.apply_confirmation(coverage, {"removal_intended": True}) is coverage
    assert coverage["confirmation"] is None
    assert fc.warning_text(None) == ""


def test_diff_features_matches_rewritten_labels_by_normalization():
    """中文改写只动标点/空白/「交互：」前缀时不算移除。"""
    parent = {
        "features": [
            {"key": "export", "label": "导出 报表（CSV）"},
            {"key": "interaction-1", "label": "交互：点击后立即刷新列表"},
        ]
    }
    current = {
        "features": [
            {"key": "export-report", "label": "导出报表CSV"},
            {"key": "refresh", "label": "点击后立即刷新列表"},
        ]
    }
    diff = fc.diff_features(parent, current)
    assert diff["removed"] == []
    assert diff["added"] == []
    assert len(diff["kept"]) == 2


def test_merge_parent_features_appends_unmentioned_old_features():
    outline = {"title": "2048", "sections": [{"name": "棋盘"}], "features": ["4×4 棋盘"]}
    parent = fc.build_snapshot(
        {
            "title": "2048",
            "sections": [{"name": "计分"}, {"name": "棋盘"}],
            "features": ["最高分 localStorage 持久化", "重新开始按钮"],
            "interactions": ["点击后重开游戏"],
        }
    )
    merged = fc.merge_parent_features(
        outline, parent, requirement="修复棋子生成动画与对齐"
    )
    labels = merged["features"]
    assert "4×4 棋盘" in labels
    assert "计分" in labels
    assert "最高分 localStorage 持久化" in labels
    assert "重新开始按钮" in labels
    # 原 Outline 不被就地修改。
    assert outline["features"] == ["4×4 棋盘"]


def test_merge_parent_features_skips_explicit_removal():
    outline = {"title": "2048", "sections": [{"name": "棋盘"}], "features": []}
    parent = fc.build_snapshot(
        {"title": "2048", "sections": [{"name": "计分"}, {"name": "棋盘"}], "features": []}
    )
    merged = fc.merge_parent_features(
        outline, parent, requirement="删除计分区，只保留棋盘"
    )
    assert "计分" not in merged["features"]


def test_requires_confirmation_blocks_unexplained_removal_until_confirmed():
    parent = fc.build_snapshot(_outline())
    current = fc.build_snapshot(
        {
            "title": "饮水",
            "sections": [{"key": "hero", "name": "首页", "blocks": []}],
            "features": ["记录饮水量", "撤销最后一杯"],
            "interactions": ["点击杯量按钮累加"],
        }
    )
    coverage = fc.check_coverage(parent, current, requirement="新增夜间模式")
    assert [item["label"] for item in coverage["unexplained_removals"]] == ["今日记录"]
    assert fc.requires_confirmation(coverage) is True
    assert fc.requires_confirmation(coverage, user_confirmed=True) is False

    explained = fc.check_coverage(parent, current, requirement="删除今日记录")
    assert fc.requires_confirmation(explained) is False

    fc.mark_user_confirmed(coverage)
    assert coverage["user_confirmed"] is True
    assert fc.warning_text(coverage) == ""


def test_build_snapshot_keeps_sections_and_interactions_when_features_are_full():
    """显式 features 达到上限也不能挤掉分节/交互，否则整页重建会误报大量移除。"""
    outline = {
        "title": "2048",
        "sections": [
            {"name": "游戏主视图区", "blocks": []},
            {"name": "控制与状态栏", "blocks": []},
            {"name": "游戏结束弹窗层", "blocks": []},
        ],
        "features": [f"功能 {index}" for index in range(1, 13)],
        "interactions": ["按下方向键后滑动", "相同数值合并", "填满后弹出结束界面"],
    }
    snapshot = fc.build_snapshot(outline)
    labels = [item["label"] for item in snapshot["features"]]
    assert len([label for label in labels if label.startswith("功能 ")]) == 12
    assert "游戏主视图区" in labels
    assert "控制与状态栏" in labels
    assert "游戏结束弹窗层" in labels
    assert "交互：按下方向键后滑动" in labels
    assert len(labels) == 12 + 3 + 3


def test_diff_features_does_not_treat_renamed_section_with_same_key_as_removal():
    parent = fc.build_snapshot(
        {"title": "2048", "sections": [{"key": "board", "name": "棋盘", "blocks": []}]}
    )
    current = fc.build_snapshot(
        {"title": "2048", "sections": [{"key": "board", "name": "游戏棋盘", "blocks": []}]}
    )
    diff = fc.diff_features(parent, current)
    assert diff["removed"] == []
    assert diff["renamed"] == [{"key": "board", "from": "棋盘", "to": "游戏棋盘"}]


def test_diff_features_keeps_section_and_interaction_when_features_list_is_full():
    """与真实 2048 失败一致：v2 显式 features 写满后，同名区块与同义交互不算移除。"""
    parent = fc.build_snapshot(
        {
            "title": "2048",
            "sections": [
                {"name": "游戏主视图区", "blocks": []},
                {"name": "控制与状态栏", "blocks": []},
                {"name": "游戏结束弹窗层", "blocks": []},
            ],
            "features": [
                "点击重新开始重置棋盘、分数及历史最高分逻辑",
                "方块颜色随数值增大而加深以区分层级",
            ],
            "interactions": [
                "用户按下方向键后，所有方块向该方向滑动直至遇到边界或其他方块",
                "两个相同数值的方块接触时，立即合并为一个双倍数值的方块并更新总分",
                "当棋盘填满且任意相邻方块数值不相同时，自动弹出游戏结束界面",
            ],
        }
    )
    current = fc.build_snapshot(
        {
            "title": "2048",
            "sections": [
                {"name": "游戏主视图区", "blocks": []},
                {"name": "控制与状态栏", "blocks": []},
                {"name": "游戏结束弹窗层", "blocks": []},
            ],
            "features": [
                "开局仅随机生成2个数字块（值为2或4），其余格子为空",
                "启动时当前分数严格初始化为0，清除预置的128分数据",
                "支持键盘方向键、屏幕滑动及界面按钮四种方式触发移动",
                "移动算法严格按行列索引计算，确保方块不越界且不发生行列对调错误",
                "相同数值方块碰撞自动合并为双倍数值，并实时累加当前分数",
                "每次有效移动后，在剩余空位中随机生成一个新的2或4方块",
                "实时检测棋盘状态，当无合法移动且无法合并时判定游戏失败",
                "点击重新开始可重置棋盘、清零分数并保留历史最高分记录",
                "支持键盘方向键及屏幕滑动触发移动",
                "相同数值方块碰撞自动合并并累加分数",
                "每次移动后在空位随机生成新方块（2或4）",
                "实时检测无合法移动时判定游戏失败",
            ],
            "interactions": [
                "按下方向键后，所有方块向该方向滑动直至遇到边界或其他方块，若发生移动则立即生成新方块",
                "两个相同数值的方块接触时，立即合并为一个双倍数值的方块，动画结束后更新总分显示",
                "当棋盘填满且任意相邻方块数值不相同时，自动弹出游戏结束界面并锁定输入",
                "点击“重新开始”按钮后，清空当前棋盘，重新生成2个起始方块，分数归零",
                "方块颜色随数值增大而加深，从浅黄(2)到深橙(2048+)形成视觉层级区分",
            ],
        }
    )
    diff = fc.diff_features(parent, current)
    assert [item["label"] for item in diff["removed"]] == []
    coverage = fc.check_coverage(parent, current, requirement="修复开局状态和移动逻辑")
    assert coverage["action"] == "pass"
    assert coverage["unexplained_removals"] == []


def test_diff_features_still_flags_genuine_removal_after_similarity_matching():
    parent = fc.build_snapshot(
        {
            "title": "饮水",
            "sections": [{"name": "今日记录"}, {"name": "统计"}],
            "features": ["导出报表"],
            "interactions": ["点击后立即刷新列表"],
        }
    )
    current = fc.build_snapshot(
        {
            "title": "饮水",
            "sections": [{"name": "首页"}],
            "features": ["记录饮水量", "撤销最后一杯"],
            "interactions": ["点击杯量按钮累加"],
        }
    )
    coverage = fc.check_coverage(parent, current, requirement="新增夜间模式")
    labels = [item["label"] for item in coverage["unexplained_removals"]]
    assert "今日记录" in labels
    assert "统计" in labels
    assert "导出报表" in labels
    assert "交互：点击后立即刷新列表" in labels
    assert coverage["action"] == "needs_confirmation"
    assert fc.requires_confirmation(coverage) is True
