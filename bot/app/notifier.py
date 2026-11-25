"""Доставка заявок получателям с повторами и учётом отправленного."""

from __future__ import annotations

import asyncio

from aiogram import Bot
from aiogram.exceptions import (
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
)

from app import repo
from app.config import settings
from app.db import Database
from app.formatting import format_lead, status_keyboard
from app.logging import get_logger

logger = get_logger(__name__)


async def recipient_ids(db: Database) -> set[int]:
    """Все, кому уходят заявки: активные аккаунты с включёнными уведомлениями + владельцы."""
    accounts = await repo.notification_recipients(db)
    ids = {account.telegram_id for account in accounts if account.telegram_id}
    ids.update(settings.owner_id_list)
    return ids


async def deliver_lead(bot: Bot | None, db: Database, public_id: str) -> int:
    """Рассылает одну заявку тем, кто её ещё не получил. Возвращает число отправок."""
    if bot is None:
        return 0

    lead = await repo.get_lead(db, public_id)
    if lead is None:
        return 0

    targets = await recipient_ids(db)
    if not targets:
        await repo.finish_delivery_pass(db, public_id, targets, "no_recipients")
        return 0

    delivered = await repo.delivered_telegram_ids(db, public_id)
    text = format_lead(lead)
    keyboard = status_keyboard(lead.public_id, lead.status)
    sent = 0
    error: str | None = None

    for telegram_id in sorted(targets - delivered):
        try:
            message = await bot.send_message(
                telegram_id,
                text,
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )
            await repo.mark_delivered(db, public_id, telegram_id, message.message_id)
            sent += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(min(exc.retry_after, 30))
            try:
                message = await bot.send_message(telegram_id, text, reply_markup=keyboard)
                await repo.mark_delivered(db, public_id, telegram_id, message.message_id)
                sent += 1
            except Exception as retry_exc:  # noqa: BLE001 - не роняем рассылку из-за одного чата
                error = f"{retry_exc.__class__.__name__}: {retry_exc}"
        except TelegramForbiddenError:
            # Пользователь заблокировал бота — выключаем ему уведомления, чтобы не спамить.
            error = "recipient blocked the bot"
            await repo.set_notify_for_telegram(db, telegram_id, False)
        except TelegramNetworkError as exc:
            error = f"network: {exc.__class__.__name__}"
        except Exception as exc:  # noqa: BLE001
            error = f"{exc.__class__.__name__}: {exc}"
        await asyncio.sleep(0.05)

    await repo.finish_delivery_pass(db, public_id, targets, error)
    logger.info(
        "lead_delivered",
        extra={"event": "delivery", "lead_id": public_id, "status": sent},
    )
    return sent


async def delivery_loop(bot: Bot | None, db: Database, stop: asyncio.Event) -> None:
    """Фоновая досылка: подхватывает заявки, пришедшие без токена или с ошибкой."""
    if bot is None:
        logger.warning("delivery_loop_disabled", extra={"event": "delivery"})
        return

    while not stop.is_set():
        try:
            leads = await repo.pending_leads(db, settings.bot_notify_batch_size)
            for lead in leads:
                if stop.is_set():
                    break
                await deliver_lead(bot, db, lead.public_id)
        except Exception:  # noqa: BLE001 - цикл не должен умирать
            logger.exception("delivery_loop_failed", extra={"event": "delivery"})

        try:
            await asyncio.wait_for(stop.wait(), timeout=settings.bot_notify_interval_seconds)
        except TimeoutError:
            continue
