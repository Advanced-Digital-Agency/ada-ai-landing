from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app import repo
from app.db import Database


@pytest.fixture()
async def db(tmp_path):
    database = Database(str(tmp_path / "bot.db"))
    await database.connect()
    yield database
    await database.close()


def lead_payload(public_id: str = "ADA-ABC123") -> dict[str, str]:
    return {
        "public_id": public_id,
        "name": "Иван",
        "contact": "@ivan",
        "email": "ivan@example.com",
        "direction": "ai-development",
        "description": "Нужен AI-агент для поддержки клиентов.",
        "source": "website_form",
        "created_at": datetime.now(UTC).isoformat(),
    }


async def test_accounts_and_sessions(db: Database) -> None:
    account = await repo.create_account(
        db, login="ivan", password="StrongPass123", role="operator", telegram_id=111
    )
    assert await repo.authenticate(db, "ivan", "StrongPass123") is not None
    assert await repo.authenticate(db, "ivan", "wrong12345") is None
    assert await repo.authenticate(db, "missing", "StrongPass123") is None

    with pytest.raises(repo.DuplicateAccount):
        await repo.create_account(db, login="IVAN", password="StrongPass123")

    await repo.create_session(db, 111, account.id, ttl_days=1)
    session_account = await repo.get_session_account(db, 111)
    assert session_account is not None and session_account.login == "ivan"
    assert await repo.delete_session(db, 111)
    assert await repo.get_session_account(db, 111) is None

    await repo.create_session(db, 111, account.id, ttl_days=30)
    await repo.set_account_active(db, "ivan", False)
    assert await repo.get_session_account(db, 111) is None
    assert await repo.authenticate(db, "ivan", "StrongPass123") is None


async def test_login_lock(db: Database) -> None:
    for _ in range(4):
        locked = await repo.register_failure(db, 500, max_attempts=5, lock_seconds=600)
        assert locked is None

    locked = await repo.register_failure(db, 500, max_attempts=5, lock_seconds=600)
    assert locked is not None and locked > datetime.now(UTC)
    assert await repo.login_lock(db, 500) is not None

    await repo.clear_failures(db, 500)
    assert await repo.login_lock(db, 500) is None


async def test_leads_save_list_and_status(db: Database) -> None:
    payload = lead_payload()
    assert await repo.save_lead(db, payload)
    assert not await repo.save_lead(db, payload)

    lead = await repo.get_lead(db, "ada-abc123")
    assert lead is not None
    assert lead.public_id == "ADA-ABC123"
    assert lead.status == "new"

    assert await repo.set_lead_status(db, "ADA-ABC123", "in_progress")
    updated = await repo.get_lead(db, "ADA-ABC123")
    assert updated is not None and updated.status == "in_progress"

    with pytest.raises(repo.InvalidStatus):
        await repo.set_lead_status(db, "ADA-ABC123", "unknown")

    assert [item.public_id for item in await repo.list_leads(db, status="new")] == []
    counts = await repo.lead_counts(db)
    assert counts["in_progress"] == 1 and counts["total"] == 1


async def test_delivery_tracking(db: Database) -> None:
    account = await repo.create_account(
        db, login="ivan", password="StrongPass123", role="operator", telegram_id=111
    )
    await repo.save_lead(db, lead_payload())

    recipients = await repo.notification_recipients(db)
    assert [item.id for item in recipients] == [account.id]

    assert await repo.delivered_telegram_ids(db, "ADA-ABC123") == set()
    await repo.mark_delivered(db, "ADA-ABC123", 111, 42)
    assert await repo.delivered_telegram_ids(db, "ADA-ABC123") == {111}

    await repo.finish_delivery_pass(db, "ADA-ABC123", {111}, None)
    delivered_at = await db.scalar(
        "SELECT delivered_at FROM leads WHERE public_id = ?", ("ADA-ABC123",)
    )
    assert delivered_at is not None
    assert await repo.pending_leads(db, 10) == []


async def test_delivery_keeps_attempts_without_recipients(db: Database) -> None:
    await repo.save_lead(db, lead_payload())
    await repo.finish_delivery_pass(db, "ADA-ABC123", set(), "no_recipients")

    row = await db.fetchone(
        "SELECT delivery_attempts, delivered_at FROM leads WHERE public_id = ?",
        ("ADA-ABC123",),
    )
    assert row is not None
    assert row["delivery_attempts"] == 0
    assert row["delivered_at"] is None
    assert len(await repo.pending_leads(db, 10)) == 1


async def test_session_expiry(db: Database) -> None:
    account = await repo.create_account(
        db, login="ivan", password="StrongPass123", role="operator", telegram_id=111
    )
    expired = (datetime.now(UTC) - timedelta(days=1)).isoformat(timespec="seconds")
    await db.execute(
        "INSERT INTO sessions(telegram_id, account_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (111, account.id, expired, expired),
    )
    assert await repo.get_session_account(db, 111) is None
