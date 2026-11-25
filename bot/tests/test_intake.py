from __future__ import annotations

import json
import time
from datetime import UTC, datetime

import pytest
from aiohttp.test_utils import TestClient, TestServer

from app.db import Database
from app.intake import create_app, normalize_payload
from app.security import sign_body


@pytest.fixture()
async def db(tmp_path):
    database = Database(str(tmp_path / "bot.db"))
    await database.connect()
    yield database
    await database.close()


@pytest.fixture()
async def client(db: Database):
    test_client = TestClient(TestServer(create_app(None, db)))
    await test_client.start_server()
    yield test_client
    await test_client.close()


def payload(public_id: str = "ADA-ABC123") -> dict[str, object]:
    return {
        "event": "lead.created",
        "public_id": public_id,
        "name": "Иван",
        "contact": "@ivan",
        "email": "ivan@example.com",
        "direction": "ai-development",
        "description": "Нужен AI-агент для поддержки клиентов.",
        "budget": "100 000 ₽",
        "source": "website_form",
        "page": "/",
        "status": "new",
        "created_at": datetime.now(UTC).isoformat(),
    }


def signed(payload_dict: dict[str, object]) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(payload_dict, ensure_ascii=False).encode()
    timestamp = str(int(time.time()))
    signature = sign_body("test-intake-secret", timestamp, body)
    return body, {
        "Content-Type": "application/json",
        "X-Bot-Timestamp": timestamp,
        "X-Bot-Signature": signature,
    }


async def test_health(client: TestClient) -> None:
    response = await client.get("/health")
    assert response.status == 200
    data = await response.json()
    assert data["status"] == "ok"
    assert data["intake"] == "configured"
    assert data["pending_leads"] == 0


async def test_signed_lead_is_accepted_once(client: TestClient, db: Database) -> None:
    body, headers = signed(payload())
    response = await client.post("/internal/leads", data=body, headers=headers)
    assert response.status == 202
    assert (await response.json())["duplicate"] is False

    response = await client.post("/internal/leads", data=body, headers=headers)
    assert response.status == 200
    assert (await response.json())["duplicate"] is True

    lead = await db.fetchone("SELECT name, status FROM leads WHERE public_id = ?", ("ADA-ABC123",))
    assert lead is not None and lead["name"] == "Иван" and lead["status"] == "new"


async def test_rejects_bad_signature(client: TestClient) -> None:
    body, headers = signed(payload())
    headers["X-Bot-Signature"] = "0" * 64
    response = await client.post("/internal/leads", data=body, headers=headers)
    assert response.status == 401
    assert (await response.json())["reason"] == "bad_signature"


async def test_rejects_stale_timestamp(client: TestClient) -> None:
    body = json.dumps(payload()).encode()
    timestamp = str(int(time.time()) - 3600)
    response = await client.post(
        "/internal/leads",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Bot-Timestamp": timestamp,
            "X-Bot-Signature": sign_body("test-intake-secret", timestamp, body),
        },
    )
    assert response.status == 401
    assert (await response.json())["reason"] == "stale_timestamp"


async def test_rejects_incomplete_payload(client: TestClient) -> None:
    incomplete = payload()
    incomplete.pop("description")
    body, headers = signed(incomplete)
    response = await client.post("/internal/leads", data=body, headers=headers)
    assert response.status == 422


def test_normalize_payload() -> None:
    normalized = normalize_payload(payload())
    assert normalized["public_id"] == "ADA-ABC123"
    assert normalized["created_at"] is not None

    spaced = payload()
    spaced["name"] = "  Иван  "
    spaced["description"] = "  "
    with pytest.raises(ValueError):
        normalize_payload(spaced)

    long_name = payload()
    long_name["name"] = "Я" * 200
    with pytest.raises(ValueError):
        normalize_payload(long_name)

    bad_date = payload()
    bad_date["created_at"] = "вчера"
    assert normalize_payload(bad_date)["created_at"] is None

    with pytest.raises(ValueError):
        normalize_payload(["not", "a", "dict"])
