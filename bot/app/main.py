"""Точка входа сервиса: long polling Telegram + внутренний HTTP-приёмник заявок."""

from __future__ import annotations

import asyncio
import signal
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.fsm.storage.memory import MemoryStorage

from app import repo
from app.config import settings
from app.db import Database
from app.handlers import router
from app.intake import start_intake
from app.logging import configure_logging, get_logger
from app.notifier import delivery_loop
from app.security import ValidationError, validate_login

logger = get_logger(__name__)


async def sync_admin_account(db: Database) -> None:
    """Создаёт или обновляет администратора из BOT_ADMIN_LOGIN / BOT_ADMIN_PASSWORD.

    Пароль в env — единственный источник правды: при старте он перезаписывает
    хэш в базе, поэтому смена пароля не требует ручных команд.
    """
    login = settings.bot_admin_login.strip()
    password = settings.bot_admin_password
    if not login or not password:
        logger.warning(
            "admin_login_skipped",
            extra={"event": "startup", "status": "BOT_ADMIN_LOGIN или BOT_ADMIN_PASSWORD не заданы"},
        )
        return

    try:
        login = validate_login(login)
    except ValidationError as exc:
        logger.error("admin_login_invalid", extra={"event": "startup", "status": str(exc)})
        return

    account = await repo.get_account_by_login(db, login)
    if account is None:
        await repo.create_account(
            db, login=login, password=password, role="admin", display_name="Админ"
        )
        logger.info("admin_created", extra={"event": "startup", "login": login})
        return

    await repo.update_admin_credentials(db, account.id, password=password)
    logger.info("admin_synced", extra={"event": "startup", "login": login})


def build_dispatcher(db: Database) -> Dispatcher:
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher["db"] = db
    dispatcher.include_router(router)
    return dispatcher


async def run() -> None:
    configure_logging(settings.log_level)
    logger.info(
        "bot_start",
        extra={
            "event": "startup",
            "status": "configured" if settings.bot_configured else "degraded",
        },
    )

    db = Database(settings.bot_db_path)
    await db.connect()
    await sync_admin_account(db)

    bot: Bot | None = None
    dispatcher: Dispatcher | None = None
    if settings.bot_configured:
        bot = Bot(
            token=settings.bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        dispatcher = build_dispatcher(db)
    else:
        logger.warning(
            "bot_token_missing",
            extra={"event": "startup", "status": "заявки копятся в SQLite, рассылка позже"},
        )

    runner = await start_intake(bot, db)
    stop = asyncio.Event()
    _install_signal_handlers(stop)
    tasks: list[asyncio.Task[None]] = []

    if bot is not None and dispatcher is not None:
        tasks.append(asyncio.create_task(_poll(dispatcher, bot), name="telegram-polling"))
    tasks.append(asyncio.create_task(delivery_loop(bot, db, stop), name="delivery"))

    await stop.wait()

    logger.info("bot_stop", extra={"event": "shutdown"})
    for task in tasks:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
    await runner.cleanup()
    if bot is not None:
        await bot.session.close()
    await db.close()


async def _poll(dispatcher: Dispatcher, bot: Bot) -> None:
    try:
        await bot.delete_webhook(drop_pending_updates=False)
    except Exception:  # noqa: BLE001 - вебхук мог не использоваться
        logger.debug("webhook_delete_failed", extra={"event": "polling"})

    while True:
        try:
            await dispatcher.start_polling(bot, handle_signals=False)
            return
        except TelegramUnauthorizedError:
            logger.error("bot_token_invalid", extra={"event": "startup"})
            return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - сеть отвалилась, перезапускаем polling
            logger.exception("polling_failed", extra={"event": "polling"})
            await asyncio.sleep(5)


def _install_signal_handlers(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            # Windows не поддерживает add_signal_handler.
            pass


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
