"""Пароли, ограничения ввода и подпись внутренних запросов.

Пароли хранятся только в виде scrypt-хэша с индивидуальной солью.
Подпись intake-запросов — HMAC-SHA256 по строке "<timestamp>.<body>",
это защищает эндпоинт от подделки и повторного воспроизведения.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time

LOGIN_RE = re.compile(r"^[a-zA-Z0-9_.-]{3,32}$")
PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32

_RESERVED_LOGINS = frozenset({"owner", "root", "admin", "system", "bot", "support"})


class ValidationError(ValueError):
    """Некорректный логин или пароль."""


def validate_login(login: str) -> str:
    cleaned = login.strip()
    if not LOGIN_RE.match(cleaned):
        raise ValidationError(
            "Логин: 3–32 символа, латиница, цифры, точка, дефис или подчёркивание."
        )
    if cleaned.lower() in _RESERVED_LOGINS:
        raise ValidationError("Этот логин зарезервирован, выберите другой.")
    return cleaned


def validate_password(password: str) -> str:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValidationError(f"Пароль должен быть не короче {PASSWORD_MIN_LENGTH} символов.")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValidationError(f"Пароль должен быть не длиннее {PASSWORD_MAX_LENGTH} символов.")
    if not re.search(r"[A-Za-zА-Яа-я]", password) or not re.search(r"\d", password):
        raise ValidationError("Пароль должен содержать буквы и хотя бы одну цифру.")
    return password


def generate_password(length: int = 16) -> str:
    """Пароль без визуально похожих символов, чтобы его можно было продиктовать."""
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    while True:
        candidate = "".join(secrets.choice(alphabet) for _ in range(length))
        if re.search(r"[A-Za-z]", candidate) and re.search(r"\d", candidate):
            return candidate


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return "scrypt${}${}${}${}${}".format(
        _SCRYPT_N,
        _SCRYPT_R,
        _SCRYPT_P,
        base64.b64encode(salt).decode(),
        base64.b64encode(digest).decode(),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n_raw, r_raw, p_raw, salt_raw, digest_raw = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_raw)
        expected = base64.b64decode(digest_raw)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_raw),
            r=int(r_raw),
            p=int(p_raw),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def sign_body(secret: str, timestamp: str, body: bytes) -> str:
    message = f"{timestamp}.".encode() + body
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_signed_body(
    secret: str,
    timestamp: str | None,
    signature: str | None,
    body: bytes,
    *,
    max_skew_seconds: int = 300,
    now: float | None = None,
) -> tuple[bool, str]:
    """Проверяет подпись и свежесть запроса. Возвращает (ок, причина отказа)."""
    if not secret:
        return False, "intake_not_configured"
    if not timestamp or not signature:
        return False, "missing_signature"

    try:
        sent_at = int(timestamp)
    except ValueError:
        return False, "bad_timestamp"

    current = int(now if now is not None else time.time())
    if abs(current - sent_at) > max_skew_seconds:
        return False, "stale_timestamp"

    expected = sign_body(secret, timestamp, body)
    if not hmac.compare_digest(signature.strip().lower(), expected):
        return False, "bad_signature"
    return True, "ok"
