"""Внутренний HTTP-приёмник заявок от backend сайта.

Порт доступен только внутри сети docker compose: наружу его не публикуем.
Каждый запрос подписан HMAC-SHA256 и имеет метку времени, поэтому подделать
заявку или переиграть старый запрос снаружи нельзя.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from aiogram import Bot
from aiohttp import web

from app import repo
from app.config import settings
from app.db import Database
from app.logging import get_logger
from app.notifier import deliver_lead
from app.security import verify_signed_body

logger = get_logger(__name__)

REQUIRED_FIELDS = ("public_id", "name", "contact", "description")
MAX_FIELD_LENGTHS = {
    "public_id": 32,
    "name": 120,
    "contact": 160,
    "email": 200,
    "direction": 60,
    "description": 4000,
    "budget": 80,
    "deadline": 80,
    "source": 40,
    "page": 200,
    "status": 20,
    "created_at": 40,
}


BOT_KEY = web.AppKey("bot", object)
DB_KEY = web.AppKey("db", Database)
TASKS_KEY = web.AppKey("tasks", set)


class PayloadError(ValueError):
    pass


def normalize_payload(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise PayloadError("Ожидался JSON-объект")

    payload: dict[str, Any] = {}
    for field, limit in MAX_FIELD_LENGTHS.items():
        value = data.get(field)
        if value is None:
            payload[field] = None
            continue
        if not isinstance(value, (str, int, float)):
            raise PayloadError(f"Поле {field} должно быть строкой")
        text = str(value).strip()
        if len(text) > limit:
            raise PayloadError(f"Поле {field} длиннее {limit} символов")
        payload[field] = text or None

    for field in REQUIRED_FIELDS:
        if not payload.get(field):
            raise PayloadError(f"Не хватает поля {field}")

    payload["public_id"] = str(payload["public_id"]).upper()
    if payload.get("created_at"):
        try:
            datetime.fromisoformat(str(payload["created_at"]).replace("Z", "+00:00"))
        except ValueError:
            payload["created_at"] = None
    return payload


def _spawn(app: web.Application, coro: Any) -> None:
    """Фоновая задача с удержанием ссылки, чтобы её не собрал GC."""
    task = asyncio.create_task(coro)
    tasks: set[asyncio.Task[Any]] = app[TASKS_KEY]
    tasks.add(task)
    task.add_done_callback(tasks.discard)


async def _health(request: web.Request) -> web.Response:
    db: Database = request.app[DB_KEY]
    pending = await db.scalar(
        "SELECT COUNT(*) FROM leads WHERE delivered_at IS NULL AND delivery_attempts < 50"
    )
    return web.json_response(
        {
            "status": "ok",
            "bot": "configured" if settings.bot_configured else "degraded",
            "intake": "configured" if settings.intake_configured else "disabled",
            "pending_leads": int(pending or 0),
        }
    )


async def _intake(request: web.Request) -> web.Response:
    if not settings.intake_configured:
        return web.json_response(
            {"status": "rejected", "reason": "intake_not_configured"}, status=503
        )

    body = await request.read()
    ok, reason = verify_signed_body(
        settings.bot_intake_secret,
        request.headers.get("X-Bot-Timestamp"),
        request.headers.get("X-Bot-Signature"),
        body,
        max_skew_seconds=settings.bot_intake_clock_skew_seconds,
    )
    if not ok:
        logger.warning("intake_rejected", extra={"event": "intake", "status": reason})
        return web.json_response({"status": "rejected", "reason": reason}, status=401)

    try:
        payload = normalize_payload(json.loads(body))
    except (json.JSONDecodeError, PayloadError) as exc:
        logger.warning("intake_bad_payload", extra={"event": "intake", "status": str(exc)})
        return web.json_response({"status": "rejected", "reason": str(exc)}, status=422)

    db: Database = request.app[DB_KEY]
    created = await repo.save_lead(db, payload)
    await repo.audit(
        db,
        action="lead_received" if created else "lead_duplicate",
        lead_id=payload["public_id"],
    )

    if created:
        _spawn(request.app, deliver_lead(request.app[BOT_KEY], db, payload["public_id"]))  # type: ignore[arg-type]

    logger.info(
        "lead_accepted",
        extra={
            "event": "intake",
            "lead_id": payload["public_id"],
            "status": "created" if created else "duplicate",
        },
    )
    return web.json_response(
        {"status": "accepted", "duplicate": not created},
        status=202 if created else 200,
    )


async def _shutdown(app: web.Application) -> None:
    tasks: set[asyncio.Task[Any]] = app[TASKS_KEY]
    for task in list(tasks):
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def create_app(bot: Bot | None, db: Database) -> web.Application:
    app = web.Application(client_max_size=settings.bot_intake_max_bytes)
    app[BOT_KEY] = bot
    app[DB_KEY] = db
    app[TASKS_KEY] = set()
    app.router.add_get("/health", _health)
    app.router.add_post("/internal/leads", _intake)
    app.on_shutdown.append(_shutdown)
    return app


async def start_intake(bot: Bot | None, db: Database) -> web.AppRunner:
    app = create_app(bot, db)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, settings.bot_intake_host, settings.bot_intake_port)
    await site.start()
    logger.info(
        "intake_started",
        extra={"event": "startup", "status": f"{settings.bot_intake_host}:{settings.bot_intake_port}"},
    )
    return runner
