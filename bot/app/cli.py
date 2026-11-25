"""Управление доступами с сервера, когда бот ещё не настроен.

    python -m app.cli create-admin owner
    python -m app.cli reset-password owner
    python -m app.cli list
    python -m app.cli stats

Пароли по умолчанию генерируются и печатаются один раз.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from app import repo
from app.config import settings
from app.db import Database
from app.security import (
    ValidationError,
    generate_password,
    hash_password,
    validate_login,
    validate_password,
)


async def _open() -> Database:
    db = Database(settings.bot_db_path)
    await db.connect()
    return db


async def create_admin(login: str, password: str | None) -> int:
    validate_login(login)
    plain = validate_password(password) if password else generate_password()
    db = await _open()
    try:
        account = await repo.create_account(
            db, login=login, password=plain, role="admin", display_name="Администратор"
        )
    except repo.DuplicateAccount:
        print(f"Логин {login} уже занят", file=sys.stderr)
        return 1
    finally:
        await db.close()

    print(f"Создан администратор: {account.login}")
    if not password:
        print(f"Пароль: {plain}")
        print("Сохраните его и удалите вывод из истории терминала.")
    return 0


async def reset_password(login: str, password: str | None) -> int:
    plain = validate_password(password) if password else generate_password()
    db = await _open()
    try:
        account = await repo.get_account_by_login(db, login)
        if account is None:
            print(f"Аккаунт {login} не найден", file=sys.stderr)
            return 1
        await db.execute(
            "UPDATE accounts SET password_hash = ? WHERE id = ?",
            (hash_password(plain), account.id),
        )
        await db.execute("DELETE FROM sessions WHERE account_id = ?", (account.id,))
        await db.execute("DELETE FROM login_attempts WHERE telegram_id = ?", (account.telegram_id,))
    finally:
        await db.close()

    print(f"Пароль обновлён для {login}")
    if not password:
        print(f"Новый пароль: {plain}")
    print("Активные сессии этого аккаунта сброшены.")
    return 0


async def list_accounts() -> int:
    db = await _open()
    try:
        accounts = await repo.list_accounts(db)
    finally:
        await db.close()

    if not accounts:
        print("Аккаунтов нет")
        return 0
    for account in accounts:
        state = "активен" if account.active else "отключён"
        telegram = account.telegram_id or "—"
        print(f"{account.login:<20} {account.role:<9} {state:<10} tg={telegram}")
    return 0


async def stats() -> int:
    db = await _open()
    try:
        counts = await repo.lead_counts(db)
    finally:
        await db.close()
    for status, amount in counts.items():
        print(f"{status}: {amount}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ada-bot", description="Управление ботом ADA")
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create-admin", help="создать администратора")
    create.add_argument("login")
    create.add_argument("password", nargs="?")

    reset = sub.add_parser("reset-password", help="сменить пароль аккаунта")
    reset.add_argument("login")
    reset.add_argument("password", nargs="?")

    sub.add_parser("list", help="список аккаунтов")
    sub.add_parser("stats", help="счётчики заявок")
    return parser


def main() -> int:
    # В Windows-консоли cp866 ломает русский вывод — переводим потоки в UTF-8.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    args = build_parser().parse_args()
    try:
        if args.command == "create-admin":
            return asyncio.run(create_admin(args.login, args.password))
        if args.command == "reset-password":
            return asyncio.run(reset_password(args.login, args.password))
        if args.command == "list":
            return asyncio.run(list_accounts())
        if args.command == "stats":
            return asyncio.run(stats())
    except ValidationError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
