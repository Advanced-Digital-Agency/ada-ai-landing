import time

import pytest

from app.security import (
    ValidationError,
    generate_password,
    hash_password,
    sign_body,
    validate_login,
    validate_password,
    verify_password,
    verify_signed_body,
)


def test_password_roundtrip() -> None:
    stored = hash_password("StrongPass123")
    assert stored.startswith("scrypt$")
    assert "StrongPass123" not in stored
    assert verify_password("StrongPass123", stored)
    assert not verify_password("strongpass123", stored)


def test_password_salt_is_unique() -> None:
    assert hash_password("StrongPass123") != hash_password("StrongPass123")


def test_password_hash_survives_garbage() -> None:
    assert not verify_password("x", "not-a-hash")
    assert not verify_password("x", "md5$1$2$3$4$5")


def test_login_policy() -> None:
    assert validate_login("ivan.petrov") == "ivan.petrov"
    with pytest.raises(ValidationError):
        validate_login("иван")
    with pytest.raises(ValidationError):
        validate_login("ab")
    with pytest.raises(ValidationError):
        validate_login("owner")


def test_password_policy() -> None:
    assert validate_password("StrongPass123") == "StrongPass123"
    with pytest.raises(ValidationError):
        validate_password("short1")
    with pytest.raises(ValidationError):
        validate_password("onlylettershere")
    with pytest.raises(ValidationError):
        validate_password("1234567890123")


def test_generated_password_is_usable() -> None:
    password = generate_password()
    assert len(password) == 16
    assert validate_password(password)


def test_signature_verification() -> None:
    secret = "s3cret"
    body = b'{"public_id":"ADA-ABC123"}'
    timestamp = str(int(time.time()))
    signature = sign_body(secret, timestamp, body)

    ok, reason = verify_signed_body(secret, timestamp, signature, body)
    assert (ok, reason) == (True, "ok")

    ok, reason = verify_signed_body(secret, timestamp, signature, body + b" ")
    assert not ok and reason == "bad_signature"

    ok, reason = verify_signed_body(secret, timestamp, "deadbeef", body)
    assert not ok and reason == "bad_signature"

    old = str(int(time.time()) - 3600)
    ok, reason = verify_signed_body(secret, old, sign_body(secret, old, body), body)
    assert not ok and reason == "stale_timestamp"

    ok, reason = verify_signed_body("", timestamp, signature, body)
    assert not ok and reason == "intake_not_configured"
