"""Все запросы к SQLite собраны здесь."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import aiosqlite

from app.db import Database
from app.models import LEAD_STATUSES, Account, Lead, parse_dt
from app.security import hash_password, verify_password

ISO = "%Y-%m-%dT%H:%M:%S%z"


class DuplicateAccount(Exception):
    """Логин или Telegram уже заняты."""


class InvalidStatus(Exception):
    """Неизвестный статус заявки."""


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime | None = None) -> str:
    return (value or _now()).isoformat(timespec="seconds")


def _row_to_account(row: aiosqlite.Row) -> Account:
    return Account(
        id=int(row["id"]),
        login=row["login"],
        role=row["role"],
        telegram_id=row["telegram_id"],
        display_name=row["display_name"],
        active=bool(row["active"]),
        notify=bool(row["notify"]),
    )


def _row_to_lead(row: aiosqlite.Row) -> Lead:
    return Lead(
        public_id=row["public_id"],
        name=row["name"],
        contact=row["contact"],
        email=row["email"],
        direction=row["direction"],
        description=row["description"],
        budget=row["budget"],
        deadline=row["deadline"],
        source=row["source"],
        page=row["page"],
        status=row["status"],
        created_at=parse_dt(row["created_at"]) or _now(),
    )


# ---------------------------------------------------------------- аккаунты


async def count_accounts(db: Database) -> int:
    return int(await db.scalar("SELECT COUNT(*) FROM accounts") or 0)


async def get_account_by_login(db: Database, login: str) -> Account | None:
    row = await db.fetchone("SELECT * FROM accounts WHERE login = ?", (login,))
    return _row_to_account(row) if row else None


async def authenticate(db: Database, login: str, password: str) -> Account | None:
    """Проверяет логин и пароль, не вынося хэш за пределы репозитория."""
    row = await db.fetchone("SELECT * FROM accounts WHERE login = ?", (login,))
    if row is None or not row["active"]:
        return None
    if not verify_password(password, str(row["password_hash"])):
        return None
    return _row_to_account(row)


async def get_account_by_telegram(db: Database, telegram_id: int) -> Account | None:
    row = await db.fetchone(
        "SELECT * FROM accounts WHERE telegram_id = ? AND active = 1", (telegram_id,)
    )
    return _row_to_account(row) if row else None


async def create_account(
    db: Database,
    *,
    login: str,
    password: str,
    role: str = "operator",
    telegram_id: int | None = None,
    display_name: str | None = None,
) -> Account:
    if role not in {"admin", "operator", "viewer"}:
        raise ValueError(f"Неизвестная роль: {role}")

    try:
        await db.execute(
            """
            INSERT INTO accounts(login, password_hash, role, telegram_id, display_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (login, hash_password(password), role, telegram_id, display_name, _iso()),
        )
    except aiosqlite.IntegrityError as exc:
        raise DuplicateAccount("Логин или Telegram уже заняты") from exc

    account = await get_account_by_login(db, login)
    if account is None:  # pragma: no cover - защита от гонки
        raise RuntimeError("Аккаунт не создался")
    return account


async def update_admin_credentials(db: Database, account_id: int, *, password: str) -> None:
    """Синхронизирует служебного админа с env: роль, активность и пароль."""
    await db.execute(
        """
        UPDATE accounts
        SET password_hash = ?, role = 'admin', active = 1, display_name = 'Админ'
        WHERE id = ?
        """,
        (hash_password(password), account_id),
    )


async def bind_admin_telegram(db: Database, account_id: int, telegram_id: int) -> None:
    """Привязывает Telegram к служебному админу, снимая прежние привязки."""
    await db.execute(
        "UPDATE accounts SET telegram_id = NULL WHERE telegram_id = ? OR id = ?",
        (telegram_id, account_id),
    )
    await db.execute(
        "UPDATE accounts SET telegram_id = ? WHERE id = ?", (telegram_id, account_id)
    )


async def bind_telegram(db: Database, account_id: int, telegram_id: int) -> None:
    try:
        await db.execute(
            "UPDATE accounts SET telegram_id = ? WHERE id = ?", (telegram_id, account_id)
        )
    except aiosqlite.IntegrityError as exc:
        raise DuplicateAccount("Этот Telegram уже привязан к другому аккаунту") from exc


async def set_account_active(db: Database, login: str, active: bool) -> bool:
    row = await db.fetchone("SELECT id FROM accounts WHERE login = ?", (login,))
    if row is None:
        return False
    await db.execute("UPDATE accounts SET active = ? WHERE id = ?", (int(active), row["id"]))
    if not active:
        await db.execute("DELETE FROM sessions WHERE account_id = ?", (row["id"],))
    return True


async def set_notify(db: Database, account_id: int, notify: bool) -> None:
    await db.execute("UPDATE accounts SET notify = ? WHERE id = ?", (int(notify), account_id))


async def set_notify_for_telegram(db: Database, telegram_id: int, notify: bool) -> None:
    await db.execute(
        "UPDATE accounts SET notify = ? WHERE telegram_id = ?", (int(notify), telegram_id)
    )


async def touch_login(db: Database, account_id: int) -> None:
    await db.execute("UPDATE accounts SET last_login_at = ? WHERE id = ?", (_iso(), account_id))


async def list_accounts(db: Database) -> list[Account]:
    rows = await db.fetchall("SELECT * FROM accounts ORDER BY role = 'admin' DESC, login")
    return [_row_to_account(row) for row in rows]


async def notification_recipients(db: Database) -> list[Account]:
    rows = await db.fetchall(
        """
        SELECT * FROM accounts
        WHERE active = 1 AND notify = 1 AND telegram_id IS NOT NULL
        ORDER BY id
        """
    )
    return [_row_to_account(row) for row in rows]


# ---------------------------------------------------------------- сессии


async def create_session(db: Database, telegram_id: int, account_id: int, ttl_days: int) -> None:
    expires_at = _iso(_now() + timedelta(days=ttl_days))
    await db.execute(
        """
        INSERT INTO sessions(telegram_id, account_id, created_at, expires_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(telegram_id) DO UPDATE SET
            account_id = excluded.account_id,
            created_at = excluded.created_at,
            expires_at = excluded.expires_at
        """,
        (telegram_id, account_id, _iso(), expires_at),
    )


async def get_session_account(db: Database, telegram_id: int) -> Account | None:
    row = await db.fetchone(
        """
        SELECT a.* FROM sessions s
        JOIN accounts a ON a.id = s.account_id
        WHERE s.telegram_id = ? AND s.expires_at > ? AND a.active = 1
        """,
        (telegram_id, _iso()),
    )
    return _row_to_account(row) if row else None


async def delete_session(db: Database, telegram_id: int) -> bool:
    row = await db.fetchone("SELECT 1 FROM sessions WHERE telegram_id = ?", (telegram_id,))
    await db.execute("DELETE FROM sessions WHERE telegram_id = ?", (telegram_id,))
    return row is not None


# ---------------------------------------------------------------- антибрутфорс


async def register_failure(
    db: Database, telegram_id: int, *, max_attempts: int, lock_seconds: int
) -> datetime | None:
    """Считает неудачную попытку. Возвращает время разблокировки, если лимит исчерпан."""
    row = await db.fetchone(
        "SELECT failures, locked_until FROM login_attempts WHERE telegram_id = ?", (telegram_id,)
    )
    failures = int(row["failures"]) if row else 0
    locked_until = parse_dt(row["locked_until"]) if row else None
    now = _now()

    if locked_until and locked_until > now:
        return locked_until

    failures = 0 if locked_until and locked_until <= now else failures
    failures += 1
    new_lock = now + timedelta(seconds=lock_seconds) if failures >= max_attempts else None
    if new_lock:
        failures = 0

    await db.execute(
        """
        INSERT INTO login_attempts(telegram_id, failures, locked_until)
        VALUES (?, ?, ?)
        ON CONFLICT(telegram_id) DO UPDATE SET
            failures = excluded.failures,
            locked_until = excluded.locked_until
        """,
        (telegram_id, failures, new_lock.isoformat(timespec="seconds") if new_lock else None),
    )
    return new_lock


async def login_lock(db: Database, telegram_id: int) -> datetime | None:
    row = await db.fetchone(
        "SELECT locked_until FROM login_attempts WHERE telegram_id = ?", (telegram_id,)
    )
    locked_until = parse_dt(row["locked_until"]) if row else None
    return locked_until if locked_until and locked_until > _now() else None


async def clear_failures(db: Database, telegram_id: int) -> None:
    await db.execute("DELETE FROM login_attempts WHERE telegram_id = ?", (telegram_id,))


# ---------------------------------------------------------------- заявки


async def save_lead(db: Database, payload: dict[str, Any]) -> bool:
    """Сохраняет заявку. False — такая уже есть (идемпотентность по public_id)."""
    try:
        await db.execute(
            """
            INSERT INTO leads(
                public_id, name, contact, email, direction, description,
                budget, deadline, source, page, status, created_at, received_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["public_id"],
                payload["name"],
                payload["contact"],
                payload.get("email"),
                payload.get("direction") or "other",
                payload["description"],
                payload.get("budget"),
                payload.get("deadline"),
                payload.get("source") or "website_form",
                payload.get("page"),
                payload.get("status") if payload.get("status") in LEAD_STATUSES else "new",
                payload.get("created_at") or _iso(),
                _iso(),
            ),
        )
    except aiosqlite.IntegrityError:
        return False
    return True


async def get_lead(db: Database, public_id: str) -> Lead | None:
    row = await db.fetchone("SELECT * FROM leads WHERE public_id = ?", (public_id.upper(),))
    return _row_to_lead(row) if row else None


async def list_leads(
    db: Database, *, status: str | None = None, limit: int = 10
) -> list[Lead]:
    if status and status not in LEAD_STATUSES:
        raise InvalidStatus(status)
    if status:
        rows = await db.fetchall(
            "SELECT * FROM leads WHERE status = ? ORDER BY created_at DESC LIMIT ?",
            (status, limit),
        )
    else:
        rows = await db.fetchall(
            "SELECT * FROM leads ORDER BY created_at DESC LIMIT ?", (limit,)
        )
    return [_row_to_lead(row) for row in rows]


async def lead_counts(db: Database) -> dict[str, int]:
    rows = await db.fetchall("SELECT status, COUNT(*) AS amount FROM leads GROUP BY status")
    counts = {row["status"]: int(row["amount"]) for row in rows}
    counts["total"] = sum(counts.values())
    return counts


async def set_lead_status(db: Database, public_id: str, status: str) -> bool:
    if status not in LEAD_STATUSES:
        raise InvalidStatus(status)
    row = await db.fetchone("SELECT 1 FROM leads WHERE public_id = ?", (public_id.upper(),))
    if row is None:
        return False
    await db.execute(
        "UPDATE leads SET status = ? WHERE public_id = ?", (status, public_id.upper())
    )
    return True


async def pending_leads(db: Database, limit: int) -> list[Lead]:
    rows = await db.fetchall(
        """
        SELECT * FROM leads
        WHERE delivered_at IS NULL AND delivery_attempts < 50
        ORDER BY received_at
        LIMIT ?
        """,
        (limit,),
    )
    return [_row_to_lead(row) for row in rows]


async def delivered_telegram_ids(db: Database, public_id: str) -> set[int]:
    rows = await db.fetchall(
        "SELECT telegram_id FROM deliveries WHERE lead_public_id = ?", (public_id,)
    )
    return {int(row["telegram_id"]) for row in rows}


async def mark_delivered(
    db: Database, public_id: str, telegram_id: int, message_id: int | None
) -> None:
    await db.execute(
        """
        INSERT OR IGNORE INTO deliveries(lead_public_id, telegram_id, sent_at, message_id)
        VALUES (?, ?, ?, ?)
        """,
        (public_id, telegram_id, _iso(), message_id),
    )


async def finish_delivery_pass(
    db: Database, public_id: str, recipient_ids: set[int], error: str | None
) -> None:
    """Закрывает проход рассылки: либо всё доставлено, либо фиксирует ошибку.

    Заявка остаётся в очереди, пока её не получит каждый актуальный получатель:
    так заявки, пришедшие до настройки бота, дойдут после первого входа.
    """
    if not recipient_ids:
        # Получателей ещё нет: не пишем в базу каждый цикл, дождёмся первого входа.
        return

    row = await db.fetchone("SELECT 1 FROM leads WHERE public_id = ?", (public_id,))
    if row is None:
        return

    pending = recipient_ids - await delivered_telegram_ids(db, public_id)
    if not pending and recipient_ids:
        await db.execute(
            "UPDATE leads SET delivered_at = ?, delivery_error = NULL WHERE public_id = ?",
            (_iso(), public_id),
        )
        return

    await db.execute(
        """
        UPDATE leads
        SET delivery_attempts = delivery_attempts + 1, delivery_error = ?
        WHERE public_id = ?
        """,
        ((error or "no_recipients")[:300], public_id),
    )


async def audit(
    db: Database,
    *,
    action: str,
    telegram_id: int | None = None,
    account_id: int | None = None,
    lead_id: str | None = None,
) -> None:
    await db.execute(
        """
        INSERT INTO audit_log(telegram_id, account_id, action, lead_id, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (telegram_id, account_id, action, lead_id, _iso()),
    )
