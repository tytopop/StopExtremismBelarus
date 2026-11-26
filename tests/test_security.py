import os

import pytest
from cryptography.fernet import Fernet


@pytest.fixture(autouse=True)
def _secret_key(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", Fernet.generate_key().decode())


def test_crypto_roundtrip():
    from utils.crypto import decrypt_field, decrypt_session, encrypt_field, encrypt_session

    assert decrypt_session(encrypt_session("session-string")) == "session-string"

    token = encrypt_field("+375291234567")
    assert token.startswith("enc:")
    assert decrypt_field(token) == "+375291234567"


def test_decrypt_field_keeps_legacy_plaintext():
    from utils.crypto import decrypt_field

    assert decrypt_field("+375291234567") == "+375291234567"
    assert decrypt_field(None) is None


def test_token_roundtrip_and_salts():
    from utils.security import DELETE_SALT, REGISTRATION_SALT, create_user_token, read_user_token

    token = create_user_token(123456789, REGISTRATION_SALT)
    assert read_user_token(token, REGISTRATION_SALT) == 123456789
    # Токен регистрации нельзя переиспользовать для удаления
    assert read_user_token(token, DELETE_SALT) is None
    # Подделанный токен отклоняется
    assert read_user_token(token + "x", REGISTRATION_SALT) is None
    assert read_user_token("", REGISTRATION_SALT) is None


def test_rate_limiter_blocks_after_limit():
    from utils.security import RateLimiter

    limiter = RateLimiter(limit=2, window_seconds=60)
    assert limiter.allow("ip") is True
    assert limiter.allow("ip") is True
    assert limiter.allow("ip") is False
    assert limiter.allow("other-ip") is True
    assert limiter.allow("") is False


def test_registration_validation():
    from app.routes import _valid_api_hash, _valid_phone

    assert _valid_api_hash("0123456789abcdef0123456789abcdef")
    assert not _valid_api_hash("0123456789ABCDEF")  # короткий
    assert not _valid_api_hash("zzzz56789abcdef0123456789abcdef0")

    assert _valid_phone("+375291234567")
    assert not _valid_phone("375291234567")  # без плюса
    assert not _valid_phone("+123")


def test_trigger_monitoring_requires_explicit_flag(monkeypatch):
    from worker import _env_flag

    monkeypatch.delenv("TRIGGER_MONITORING_ENABLED", raising=False)
    assert _env_flag("TRIGGER_MONITORING_ENABLED") is False
    for off in ("0", "false", "off", "no", ""):
        monkeypatch.setenv("TRIGGER_MONITORING_ENABLED", off)
        assert _env_flag("TRIGGER_MONITORING_ENABLED") is False
    for on in ("1", "true", "yes", "on"):
        monkeypatch.setenv("TRIGGER_MONITORING_ENABLED", on)
        assert _env_flag("TRIGGER_MONITORING_ENABLED") is True


def test_parser_extracts_telegram_resources():
    from core.parser import extract_telegram_resources

    text = (
        "Канал https://t.me/nexta_live признан экстремистским. "
        "В Telegram: @some_channel_1 и https://t.me/another_chan. "
        "ID 1234567890 указан как идентификатор канала."
    )
    resources = extract_telegram_resources(text)

    assert "nexta_live" in resources
    assert "another_chan" in resources
    assert "some_channel_1" in resources
    assert "id_1234567890" in resources
    assert all(r == r.lower() for r in resources)
