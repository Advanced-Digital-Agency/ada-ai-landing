"""SQLite-хранилище бота.

Один файл, WAL-режим, никаких ORM: на маленьком VPS это дешевле всего
и по памяти, и по диску. Все записи идут через один asyncio.Lock, чтобы
несколько корутин не смешивали транзакции.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import aiosqlite

from app.logging import get_logger

logger = get_logger(__name__)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    login         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'operator'
                  CHECK (role IN ('admin', 'operator', 'viewer')),
    telegram_id   INTEGER UNIQUE,
    display_name  TEXT,
    active        INTEGER NOT NULL DEFAULT 1,
    notify        INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    telegram_id INTEGER PRIMARY KEY,
    account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS login_attempts (
    telegram_id  INTEGER PRIMARY KEY,
    failures     INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT
);

CREATE TABLE IF NOT EXISTS leads (
    public_id         TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    contact           TEXT NOT NULL,
    email             TEXT,
    direction         TEXT NOT NULL DEFAULT 'other',
    description       TEXT NOT NULL,
    budget            TEXT,
    deadline          TEXT,
    source            TEXT NOT NULL DEFAULT 'website_form',
    page              TEXT,
    status            TEXT NOT NULL DEFAULT 'new',
    created_at        TEXT NOT NULL,
    received_at       TEXT NOT NULL,
    delivered_at      TEXT,
    delivery_attempts INTEGER NOT NULL DEFAULT 0,
    delivery_error    TEXT
);

CREATE INDEX IF NOT EXISTS ix_leads_status_created ON leads(status, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_leads_pending ON leads(delivered_at, received_at);

CREATE TABLE IF NOT EXISTS deliveries (
    lead_public_id TEXT NOT NULL,
    telegram_id    INTEGER NOT NULL,
    sent_at        TEXT NOT NULL,
    message_id     INTEGER,
    PRIMARY KEY (lead_public_id, telegram_id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER,
    account_id INTEGER,
    action     TEXT NOT NULL,
    lead_id    TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_audit_created ON audit_log(created_at DESC);
"""


class Database:
    """Тонкая обёртка над aiosqlite с одной общей транзакционной очередью."""

    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self.path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA journal_mode=WAL")
        await conn.execute("PRAGMA synchronous=NORMAL")
        await conn.execute("PRAGMA foreign_keys=ON")
        await conn.execute("PRAGMA busy_timeout=5000")
        await conn.execute("PRAGMA wal_autocheckpoint=512")
        await conn.executescript(SCHEMA)
        await conn.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        await conn.commit()
        self._conn = conn
        logger.info("db_ready", extra={"event": "db"})

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("База не открыта: вызовите connect()")
        return self._conn

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> None:
        async with self._lock:
            await self.conn.execute(sql, params)
            await self.conn.commit()

    async def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        async with self._lock:
            await self.conn.executemany(sql, rows)
            await self.conn.commit()

    async def fetchone(self, sql: str, params: Sequence[Any] = ()) -> aiosqlite.Row | None:
        async with self.conn.execute(sql, params) as cursor:
            return await cursor.fetchone()

    async def fetchall(self, sql: str, params: Sequence[Any] = ()) -> list[aiosqlite.Row]:
        async with self.conn.execute(sql, params) as cursor:
            return list(await cursor.fetchall())

    async def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = await self.fetchone(sql, params)
        return row[0] if row is not None else None
