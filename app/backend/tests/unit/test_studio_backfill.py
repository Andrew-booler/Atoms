"""Phase 18 范围 8：历史回填字段单测（零数据库、零模型）。"""
from types import SimpleNamespace

from services import studio_backfill


def _version(**overrides):
    base = dict(
        id=1,
        internal_version_no=1,
        revision_note=None,
        outline_json=None,
        feature_snapshot=None,
        generation_mode=None,
        change_kind=None,
        parent_version_id=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_infer_change_kind_is_deterministic():
    assert studio_backfill.infer_change_kind(_version(internal_version_no=1)) == "initial"
    assert (
        studio_backfill.infer_change_kind(_version(internal_version_no=2, revision_note="改标题"))
        == "revision"
    )
    assert studio_backfill.infer_change_kind(_version(internal_version_no=3)) == "feature"


def test_iteration_fields_keep_unknown_values_empty():
    version = _version(id=2, internal_version_no=2, revision_note="改标题")
    previous = _version(id=1, internal_version_no=1)

    fields = studio_backfill.iteration_fields(version, previous, iteration_no=2)

    assert fields["requirement"] == ""
    assert fields["plan_json"] is None
    assert fields["summary"] is None
    assert fields["context_manifest"] is None
    assert fields["feature_snapshot"] is None
    assert fields["parent_version_id"] == 1
    assert fields["result_version_id"] == 2
    assert fields["generation_mode"] == "full"
    assert fields["change_kind"] == "revision"


def test_iteration_fields_keep_existing_parent_and_generation_mode():
    version = _version(
        id=5,
        internal_version_no=5,
        parent_version_id=3,
        generation_mode="section_patch",
    )
    previous = _version(id=4, internal_version_no=4)

    fields = studio_backfill.iteration_fields(version, previous, iteration_no=5)

    assert fields["parent_version_id"] == 3
    assert fields["generation_mode"] == "section_patch"
