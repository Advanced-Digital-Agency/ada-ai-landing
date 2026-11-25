"""Клиент админ-API сайта: бот меняет статус заявки в основной базе."""

from __future__ import annotations

import httpx

from app.config import settings
from app.logging import get_logger
from app.models import LEAD_STATUSES

logger = get_logger(__name__)


class BackendUnavailable(Exception):
    """Сайт не ответил или отказал — статус в боте менять не нужно."""


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.admin_token}"}


async def update_lead_status(public_id: str, status: str) -> None:
    if status not in LEAD_STATUSES:
        raise ValueError(f"Неизвестный статус: {status}")
    if not settings.backend_status_sync_enabled:
        raise BackendUnavailable("ADMIN_TOKEN не задан — статус некуда отправлять")

    url = f"{settings.ada_api_url.rstrip('/')}/api/admin/leads/{public_id}"
    try:
        async with httpx.AsyncClient(timeout=settings.ada_timeout_seconds) as client:
            response = await client.patch(url, json={"status": status}, headers=_headers())
    except httpx.HTTPError as exc:
        logger.warning(
            "backend_unreachable",
            extra={"event": "backend", "lead_id": public_id, "status": status},
        )
        raise BackendUnavailable(f"Сайт недоступен: {exc.__class__.__name__}") from exc

    if response.status_code == 404:
        raise BackendUnavailable("Заявка не найдена в базе сайта")
    if response.status_code >= 400:
        logger.warning(
            "backend_rejected",
            extra={
                "event": "backend",
                "lead_id": public_id,
                "status": response.status_code,
            },
        )
        raise BackendUnavailable(f"Сайт ответил {response.status_code}")


async def health() -> dict[str, object]:
    url = f"{settings.ada_api_url.rstrip('/')}/api/health"
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            response = await client.get(url)
        return {"reachable": response.status_code < 400, "status": response.status_code}
    except httpx.HTTPError:
        return {"reachable": False, "status": None}
