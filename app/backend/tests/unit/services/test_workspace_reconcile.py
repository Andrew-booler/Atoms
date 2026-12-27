from services.workspace_reconcile import (
    ACTION_DANGLING_TAG,
    ACTION_ORPHAN_TAG,
    ACTION_RESTORE,
    ACTION_TAG_DRIFT,
    ACTION_TAG_REWRITTEN,
    detect_dangling_tags,
    detect_orphan_tags,
    detect_tag_drift,
    detect_tag_rewrites,
    record_repair,
)


class _Version:
    def __init__(self, tag, commit_sha=None):
        self.tag = tag
        self.commit_sha = commit_sha


class _FakeDb:
    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)


def test_detect_orphan_tags_only_returns_unknown():
    assert detect_orphan_tags(["v1", "v2", "v3"], {"v1"}) == ["v2", "v3"]


def test_detect_orphan_tags_empty():
    assert detect_orphan_tags(["v1"], {"v1", "v2"}) == []


def test_detect_dangling_tags_flags_missing_tag():
    versions = [_Version("v1"), _Version("v2"), _Version(None)]
    result = detect_dangling_tags(versions, {"v1"})
    assert [v.tag for v in result] == ["v2"]


def test_detect_dangling_tags_ignores_untagged():
    assert detect_dangling_tags([_Version(None)], {"v1"}) == []


def test_detect_tag_drift_flags_mismatched_commit():
    versions = [
        _Version("v1", "sha-1"),
        _Version("v2", "sha-2"),
        _Version(None, "sha-3"),
        _Version("v3", None),
    ]
    drifted = detect_tag_drift(versions, {"v1": "sha-1", "v2": "sha-2-rewritten"})
    assert [item.tag for item in drifted] == ["v2"]


def test_detect_tag_drift_ignores_missing_tag():
    # tag 在仓库里不存在属于“指针失效”，不在本规则里重复报告。
    assert detect_tag_drift([_Version("v1", "sha-1")], {}) == []


def test_detect_tag_rewrites_reports_only_moved_tags():
    reflogs = {
        "v1": ["sha-b", "sha-a"],
        "v2": ["sha-c"],
        "v3": [],
    }
    assert detect_tag_rewrites(reflogs) == ["v1"]


def test_record_repair_adds_audit_row():
    db = _FakeDb()
    record_repair(
        db,
        user_id="u1",
        project_id=7,
        action=ACTION_ORPHAN_TAG,
        version_id=None,
        details="tag=v9",
    )
    assert len(db.added) == 1
    repair = db.added[0]
    assert repair.user_id == "u1"
    assert repair.project_id == 7
    assert repair.action == ACTION_ORPHAN_TAG
    assert repair.details == "tag=v9"


def test_record_repair_dangling_action():
    db = _FakeDb()
    record_repair(db, user_id="u1", project_id=7, action=ACTION_DANGLING_TAG, version_id=3)
    assert db.added[0].action == ACTION_DANGLING_TAG
    assert db.added[0].version_id == 3


def test_tag_audit_actions_are_distinct():
    assert len({ACTION_ORPHAN_TAG, ACTION_DANGLING_TAG, ACTION_TAG_DRIFT, ACTION_TAG_REWRITTEN, ACTION_RESTORE}) == 5
