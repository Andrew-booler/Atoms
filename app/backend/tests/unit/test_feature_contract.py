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
    assert snapshot["source"] == "derived"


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
    assert coverage["explained_removals"][0]["label"] == "首页"
    assert coverage["explained_removals"][0]["reason"] == "still_present"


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
