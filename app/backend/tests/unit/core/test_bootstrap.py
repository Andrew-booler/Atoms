import pytest

from core import bootstrap, error_codes
from core.bootstrap import validate_artifact_root, validate_schema_meta_identity
from core.exceptions import AppError


def test_validate_artifact_root_rejects_source_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_ROOT", str(bootstrap._SOURCE_ROOT))
    with pytest.raises(AppError) as exc_info:
        validate_artifact_root()
    assert exc_info.value.code == error_codes.ARTIFACT_ROOT_INVALID


def test_validate_artifact_root_ok(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    assert validate_artifact_root() == (tmp_path / "artifacts").resolve()


def test_validate_schema_meta_identity_ok():
    validate_schema_meta_identity(release_value="2.0", namespace_value="atoms2", schema_version=1)


def test_validate_schema_meta_identity_missing():
    with pytest.raises(AppError) as exc_info:
        validate_schema_meta_identity(release_value=None, namespace_value="atoms2", schema_version=1)
    assert exc_info.value.code == error_codes.DB_SCHEMA_META_MISSING


def test_validate_schema_meta_identity_release_mismatch(monkeypatch):
    monkeypatch.setenv("APP_RELEASE", "2.0")
    with pytest.raises(AppError) as exc_info:
        validate_schema_meta_identity(release_value="1.x", namespace_value="atoms2", schema_version=1)
    assert exc_info.value.code == error_codes.DB_RELEASE_MISMATCH


def test_validate_schema_meta_identity_namespace_mismatch(monkeypatch):
    monkeypatch.setenv("APP_DATA_NAMESPACE", "atoms2")
    with pytest.raises(AppError) as exc_info:
        validate_schema_meta_identity(release_value="2.0", namespace_value="atoms1", schema_version=1)
    assert exc_info.value.code == error_codes.DB_NAMESPACE_MISMATCH


def test_validate_schema_meta_identity_schema_version_mismatch(monkeypatch):
    monkeypatch.setenv("APP_SCHEMA_VERSION", "1")
    with pytest.raises(AppError) as exc_info:
        validate_schema_meta_identity(release_value="2.0", namespace_value="atoms2", schema_version=2)
    assert exc_info.value.code == error_codes.DB_SCHEMA_VERSION_MISMATCH
