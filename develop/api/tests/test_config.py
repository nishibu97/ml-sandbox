import pytest

from app.core.config import Settings, get_settings


def test_get_settings_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    assert get_settings() == Settings(port=8000, log_level="info")


def test_get_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PORT", "9000")
    monkeypatch.setenv("LOG_LEVEL", "debug")

    assert get_settings() == Settings(port=9000, log_level="debug")
