"""Phase 18 范围 7：版本详情组装单测（零数据库、零模型）。"""
import json
from types import SimpleNamespace

from services import version_detail


def _version(**overrides):
    base = dict(
        id=1,
        project_id=10,
        internal_version_no=1,
        label="第一版",
        created_at=None,
        plan_summary=None,
        change_kind="initial",
        generation_mode="full",
        revision_note=None,
        outline_json=None,
        feature_snapshot=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _iteration(**overrides):
    base = dict(
        requirement="记录每日饮水",
        change_kind="revision",
        generation_mode="section_patch",
        context_manifest_dict=lambda: None,
        plan_payload=lambda: None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _snapshot(*labels):
    return {
        "version": 1,
        "source": "outline.features",
        "features": [{"key": label, "label": label} for label in labels],
    }


def test_stored_snapshot_requires_persisted_shape():
    assert version_detail.stored_snapshot(_version()) is None
    assert version_detail.stored_snapshot(_version(feature_snapshot="not-json")) is None
    assert version_detail.stored_snapshot(_version(feature_snapshot=json.dumps({"features": []}))) is None

    snapshot = _snapshot("记录饮水量")
    assert version_detail.stored_snapshot(_version(feature_snapshot=json.dumps(snapshot))) == snapshot


def test_feature_diff_uses_stored_snapshots_only():
    previous = _version(
        id=1, internal_version_no=1, feature_snapshot=json.dumps(_snapshot("记录饮水量", "导出报表"))
    )
    current = _version(
        id=2, internal_version_no=2, feature_snapshot=json.dumps(_snapshot("记录饮水量", "夜间模式"))
    )

    diff, reason = version_detail.build_feature_diff(current, previous)
    assert reason is None
    assert diff["previous_version_id"] == 1
    assert diff["previous_version_tag"] is None
    assert [item["label"] for item in diff["added"]] == ["夜间模式"]
    assert [item["label"] for item in diff["removed"]] == ["导出报表"]
    assert diff["kept_count"] == 1


def test_feature_diff_reports_missing_snapshot_without_recompute():
    previous = _version(id=1, internal_version_no=1)
    current_with_snapshot = _version(id=2, internal_version_no=2, feature_snapshot=json.dumps(_snapshot("首页")))
    current_without_snapshot = _version(id=2, internal_version_no=2)

    assert version_detail.build_feature_diff(current_without_snapshot, previous) == (
        None,
        version_detail.DIFF_CURRENT_MISSING,
    )
    assert version_detail.build_feature_diff(current_with_snapshot, None) == (
        None,
        version_detail.DIFF_NO_PREVIOUS,
    )
    assert version_detail.build_feature_diff(current_with_snapshot, previous) == (
        None,
        version_detail.DIFF_PREVIOUS_MISSING,
    )


def test_build_version_detail_exposes_iteration_and_generation_fields():
    outline = {"title": "饮水", "sections": [{"name": "首页", "blocks": []}]}
    version = _version(
        id=2,
        internal_version_no=2,
        label="加夜间模式",
        outline_json=json.dumps(outline, ensure_ascii=False),
        feature_snapshot=json.dumps(_snapshot("记录饮水量", "夜间模式")),
        change_kind=None,
        generation_mode=None,
        revision_note="加上夜间模式",
    )
    iteration = _iteration(
        context_manifest_dict=lambda: {"fallback_reason": "section_patch_failed:bad_patch"},
        plan_payload=lambda: {"summary": "做一个饮水追踪器"},
    )
    previous = _version(
        id=1,
        internal_version_no=1,
        tag="v1",
        feature_snapshot=json.dumps(_snapshot("记录饮水量")),
        label="第一版",
    )

    detail = version_detail.build_version_detail(version, iteration, previous)

    assert detail["requirement"] == "记录每日饮水"
    assert detail["change_kind"] == "revision"
    assert detail["generation_mode"] == "section_patch"
    assert detail["fallback_reason"] == "section_patch_failed:bad_patch"
    assert detail["plan_summary"] == "做一个饮水追踪器"
    assert detail["outline"] == outline
    assert detail["feature_snapshot_status"] == version_detail.SNAPSHOT_STORED
    assert detail["previous_version"]["id"] == 1
    assert detail["previous_version"]["internal_version_no"] == 1
    assert detail["previous_version"]["tag"] == "v1"
    assert detail["feature_diff"]["previous_version_tag"] == "v1"
    assert detail["feature_diff_reason"] is None


def test_build_version_detail_marks_legacy_missing_snapshot():
    version = _version(id=3, internal_version_no=3, feature_snapshot=None, outline_json=None)
    detail = version_detail.build_version_detail(version, None, None)

    assert detail["feature_snapshot"] is None
    assert detail["feature_snapshot_status"] == version_detail.SNAPSHOT_MISSING
    assert detail["outline"] is None
    assert detail["requirement"] is None
    assert detail["previous_version"] is None
    assert detail["feature_diff"] is None
    assert detail["feature_diff_reason"] == version_detail.DIFF_CURRENT_MISSING


def test_read_version_artifact_returns_none_without_tag():
    assert version_detail.read_version_artifact(_version()) is None


def test_version_ref_prefers_commit_then_tag():
    assert version_detail.version_ref(_version(commit_sha="sha-1", tag="v1")) == "sha-1"
    assert version_detail.version_ref(_version(tag="v1")) == "v1"
    assert version_detail.version_ref(_version(commit_sha=None, tag=None)) is None


def test_build_version_detail_artifact_html_defaults_to_none_without_tag():
    detail = version_detail.build_version_detail(_version(), None, None)
    assert detail["artifact_html"] is None
    assert detail["tag"] is None


def test_build_version_detail_exposes_version_tag_when_saved():
    detail = version_detail.build_version_detail(_version(tag="v2"), None, None)
    assert detail["tag"] == "v2"
