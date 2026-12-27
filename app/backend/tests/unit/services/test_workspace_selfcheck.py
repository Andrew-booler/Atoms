"""启动自检单测：对账只报告/登记审计，不改 tag；启动失败不阻断。"""
import subprocess

from services import workspace_selfcheck
from services.snapshot import SnapshotService
from services.workspace_reconcile import ACTION_TAG_DRIFT, ACTION_TAG_REWRITTEN


class _FakeDb:
    def __init__(self, existing=None):
        self.added = []
        self._existing = existing or []

    async def execute(self, _stmt):
        return _Rows(self._existing)

    def add(self, obj):
        self.added.append(obj)


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def scalars(self):
        return self


class _Version:
    def __init__(self, version_id, tag, commit_sha):
        self.id = version_id
        self.tag = tag
        self.commit_sha = commit_sha


class _FakeSession:
    def __init__(self, projects, versions, audits=None):
        self.projects = projects
        self.versions = versions
        self.audits = audits or []
        self.added = []
        self.calls = 0
        self.committed = False

    async def execute(self, _stmt):
        self.calls += 1
        if self.calls == 1:
            return _Rows(self.projects)
        if self.calls == 2:
            return _Rows(self.versions)
        return _Rows(self.audits)

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.committed = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False


class _BrokenSession:
    async def __aenter__(self):
        raise RuntimeError("database unavailable")

    async def __aexit__(self, *_exc):
        return False


def _repo_with_drift(tmp_path):
    """仓库里 v1 先指向 c1，再被外部强改到 c2；数据库仍记录 c1。"""
    repo = tmp_path / "repo"
    svc = SnapshotService(repo)
    svc.init_repo()
    first, _ = svc.commit("<html>first</html>")
    svc.create_tag("v1")
    second, _ = svc.commit("<html>second</html>")
    subprocess.run(
        ["git", "-C", str(repo), "tag", "-f", "v1", second],
        check=True,
        capture_output=True,
    )
    return svc, first, second


async def test_reconcile_project_audits_drift_and_rewrite(tmp_path):
    svc, first, second = _repo_with_drift(tmp_path)
    db = _FakeDb()
    version = _Version(11, "v1", first)

    result = await workspace_selfcheck.reconcile_project(
        db, snapshot=svc, versions=[version], user_id="u1", project_id=5
    )

    assert result["tag_drift_version_ids"] == [11]
    assert result["tag_rewritten"] == ["v1"]
    assert result["issues"] == 2
    actions = sorted(row.action for row in db.added)
    assert actions == sorted([ACTION_TAG_DRIFT, ACTION_TAG_REWRITTEN])
    # 只报告不修：tag 仍指向被强改后的提交。
    assert svc.tag_sha("v1") == second


async def test_reconcile_project_dedupes_repeated_audits(tmp_path):
    svc, first, _ = _repo_with_drift(tmp_path)
    version = _Version(11, "v1", first)
    first_db = _FakeDb()

    await workspace_selfcheck.reconcile_project(
        first_db, snapshot=svc, versions=[version], user_id="u1", project_id=5
    )
    existing = [(row.action, row.version_id, row.details) for row in first_db.added]
    second_db = _FakeDb(existing=existing)

    again = await workspace_selfcheck.reconcile_project(
        second_db, snapshot=svc, versions=[version], user_id="u1", project_id=5
    )

    assert again["issues"] == 2
    assert again["audited"] == 0
    assert second_db.added == []


async def test_run_startup_selfcheck_scans_projects_and_sets_last_run(tmp_path):
    svc, first, _ = _repo_with_drift(tmp_path)
    project_id = 5
    user_id = "u1"
    # 让项目仓库路径与 core.workspace 的布局一致。
    from core.workspace import project_repo_dir

    target = project_repo_dir(tmp_path, user_id, project_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    svc.repo_dir.rename(target)
    session = _FakeSession([(project_id, user_id)], [_Version(11, "v1", first)])

    summary = await workspace_selfcheck.run_startup_selfcheck(
        lambda: session, artifact_root=tmp_path
    )

    assert summary["projects"] == 1
    assert summary["checked_projects"] == 1
    assert summary["errors"] == 0
    assert summary["audits"] == 2
    assert session.committed is True
    assert workspace_selfcheck.LAST_RUN is summary


async def test_run_startup_selfcheck_never_raises_and_records_error(tmp_path):
    summary = await workspace_selfcheck.run_startup_selfcheck(
        lambda: _BrokenSession(), artifact_root=tmp_path
    )

    assert summary["errors"] == 1
    assert summary["skipped_reason"] == "RuntimeError"
    assert "finished_at" in summary
    assert workspace_selfcheck.LAST_RUN is summary
