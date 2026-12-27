import pytest

from core import error_codes, provider_config
from core.exceptions import AppError


def test_resolve_provider_kind_real(monkeypatch):
    monkeypatch.setenv("APP_PROVIDER", "real")
    assert provider_config.resolve_provider_kind() == provider_config.PROVIDER_REAL


def test_resolve_provider_kind_mock_case_insensitive(monkeypatch):
    monkeypatch.setenv("APP_PROVIDER", " MOCK ")
    assert provider_config.resolve_provider_kind() == provider_config.PROVIDER_MOCK


def test_resolve_provider_kind_missing(monkeypatch):
    monkeypatch.delenv("APP_PROVIDER", raising=False)
    with pytest.raises(AppError) as exc_info:
        provider_config.resolve_provider_kind()
    assert exc_info.value.code == error_codes.PROVIDER_CONFIG_MISSING


def test_resolve_provider_kind_invalid(monkeypatch):
    monkeypatch.setenv("APP_PROVIDER", "auto")
    with pytest.raises(AppError) as exc_info:
        provider_config.resolve_provider_kind()
    assert exc_info.value.code == error_codes.PROVIDER_CONFIG_INVALID


def test_validate_provider_config_returns_kind(monkeypatch):
    monkeypatch.setenv("APP_PROVIDER", "mock")
    assert provider_config.validate_provider_config() == provider_config.PROVIDER_MOCK
