"""Уведомления о заявках в Telegram.

Основной путь — внутренний сервис bot/: он хранит заявки, рассылает их
получателям, умеет досылать позже и менять статусы. Прямая отправка через
Bot API осталась запасным вариантом, если BOT_INTAKE_URL не настроен.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import time

import httpx

from app.core.config import settings
from app.core.logging import get_logger
from app.models.lead import Lead

logger = get_logger(__name__)

DIRECTION_LABELS = {
    "web-development": "Web-разработка",
    "backend": "Backend / API",
    "ai-development": "AI-разработка",
    "automation": "Автоматизация",
    "chatbots": "Чат-боты",
    "other": "Другое",
}


def format_lead_message(lead: Lead) -> str:
    lines = [
        "<b>Новая заявка</b>",
        f"<b>{html.escape(lead.public_id)}</b>",
        "",
        f"Имя: {html.escape(lead.name)}",
        f"Контакт: {html.escape(lead.contact)}",
    ]
    if lead.email:
        lines.append(f"Email: {html.escape(lead.email)}")
    lines += [
        f"Направление: {html.escape(DIRECTION_LABELS.get(lead.direction, lead.direction))}",
        "",
        f"Задача: {html.escape(lead.description)}",
    ]
    if lead.budget:
        lines.append(f"Бюджет: {html.escape(lead.budget)}")
    if lead.deadline:
        lines.append(f"Сроки: {html.escape(lead.deadline)}")
    if lead.page:
        lines.append(f"Страница: {html.escape(lead.page)}")
    lines.append(f"Источник: {html.escape(lead.source)}")
    lines.append(f"Создана: {lead.created_at:%d.%m.%Y %H:%M} UTC")
    return "\n".join(lines)


def lead_payload(lead: Lead) -> dict[str, object]:
    """Контракт с сервисом bot/app/intake.py."""
    return {
        "event": "lead.created",
        "public_id": lead.public_id,
        "name": lead.name,
        "contact": lead.contact,
        "email": lead.email,
        "direction": lead.direction,
        "description": lead.description,
        "budget": lead.budget,
        "deadline": lead.deadline,
        "source": lead.source,
        "page": lead.page,
        "status": lead.status,
        "created_at": lead.created_at.isoformat() if lead.created_at else None,
    }


def sign_bot_request(secret: str, timestamp: str, body: bytes) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        f"{timestamp}.".encode() + body,
        hashlib.sha256,
    ).hexdigest()


async def _send_to_bot(lead: Lead) -> tuple[bool, str | None]:
    body = json.dumps(
        lead_payload(lead), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    timestamp = str(int(time.time()))

    headers = {
        "Content-Type": "application/json",
        "X-Bot-Timestamp": timestamp,
        "X-Bot-Signature": sign_bot_request(settings.bot_intake_secret, timestamp, body),
    }

    try:
        async with httpx.AsyncClient(timeout=settings.bot_intake_timeout_seconds) as client:
            response = await client.post(settings.bot_intake_url, content=body, headers=headers)
    except httpx.HTTPError as exc:
        logger.warning(
            "bot_intake_unreachable",
            extra={"event": "telegram", "lead_id": lead.public_id},
        )
        return False, f"bot_network: {exc.__class__.__name__}"

    if response.status_code >= 400:
        logger.warning(
            "bot_intake_rejected",
            extra={
                "event": "telegram",
                "lead_id": lead.public_id,
                "status": response.status_code,
            },
        )
        return False, f"bot_http_{response.status_code}"

    logger.info("bot_intake_accepted", extra={"event": "telegram", "lead_id": lead.public_id})
    return True, None


async def _send_direct(lead: Lead) -> tuple[bool, str | None]:
    if not settings.telegram_direct_configured:
        return False, "telegram_not_configured"

    url = f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage"
    payload = {
        "chat_id": settings.telegram_chat_id,
        "text": format_lead_message(lead),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }

    try:
        async with httpx.AsyncClient(timeout=settings.telegram_timeout_seconds) as client:
            response = await client.post(url, json=payload)
    except httpx.HTTPError as exc:  # сеть, таймауты
        logger.warning("telegram_unreachable", extra={"event": "telegram", "lead_id": lead.public_id})
        return False, f"network: {exc.__class__.__name__}"

    if response.status_code >= 400:
        logger.warning(
            "telegram_rejected",
            extra={"event": "telegram", "lead_id": lead.public_id, "status": response.status_code},
        )
        return False, f"http_{response.status_code}"

    logger.info("telegram_sent", extra={"event": "telegram", "lead_id": lead.public_id})
    return True, None


async def send_lead_notification(lead: Lead) -> tuple[bool, str | None]:
    """Возвращает (отправлено, текст_ошибки)."""
    if settings.bot_intake_configured:
        sent, error = await _send_to_bot(lead)
        if sent or not settings.telegram_direct_configured:
            return sent, error
        # Бот недоступен — пробуем уведомить напрямую, чтобы заявка не потерялась.
        logger.warning(
            "bot_intake_fallback",
            extra={"event": "telegram", "lead_id": lead.public_id},
        )

    if not settings.telegram_direct_configured:
        logger.info("telegram_skipped", extra={"event": "telegram", "lead_id": lead.public_id})
        return False, "telegram_not_configured"

    return await _send_direct(lead)
