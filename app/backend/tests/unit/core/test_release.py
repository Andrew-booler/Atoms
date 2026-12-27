from core import release


def test_expected_release_default(monkeypatch):
    monkeypatch.delenv("APP_RELEASE", raising=False)
    assert release.expected_release() == "2.0"


def test_expected_release_from_env(monkeypatch):
    monkeypatch.setenv("APP_RELEASE", "2.1")
    assert release.expected_release() == "2.1"


def test_expected_namespace_default(monkeypatch):
    monkeypatch.delenv("APP_DATA_NAMESPACE", raising=False)
    assert release.expected_namespace() == "atoms2"


def test_expected_namespace_from_env(monkeypatch):
    monkeypatch.setenv("APP_DATA_NAMESPACE", "atoms3")
    assert release.expected_namespace() == "atoms3"


def test_expected_schema_version_default(monkeypatch):
    monkeypatch.delenv("APP_SCHEMA_VERSION", raising=False)
    assert release.expected_schema_version() == 1


def test_expected_schema_version_from_env(monkeypatch):
    monkeypatch.setenv("APP_SCHEMA_VERSION", "2")
    assert release.expected_schema_version() == 2
