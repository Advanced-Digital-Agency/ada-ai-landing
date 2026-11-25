"""Модели данных бота (без ORM: только dataclass-представления строк SQLite)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

ROLES = ("admin", "operator", "viewer")
ROLE_LABELS = {
    "admin": "администратор",
    "operator": "оператор",
    "viewer": "наблюдатель",
}

LEAD_STATUSES = ("new", "in_progress", "contacted", "won", "lost", "spam")
LEAD_STATUS_LABELS = {
    "new": "🆕 Новая",
    "in_progress": "🛠 В работе",
    "contacted": "📞 Связались",
    "won": "✅ Успех",
    "lost": "❌ Отказ",
    "spam": "🚫 Спам",
}

# Кнопки смены статуса: (статус, подпись)
STATUS_BUTTONS = (
    ("in_progress", "🛠 В работу"),
    ("contacted", "📞 Связались"),
    ("won", "✅ Успех"),
    ("lost", "❌ Отказ"),
)

DIRECTION_LABELS = {
    "web-development": "Web-разработка",
    "backend": "Backend / API",
    "ai-development": "AI-разработка",
    "automation": "Автоматизация",
    "chatbots": "Чат-боты",
    "website-maintenance": "Поддержка сайта",
    "server-administration": "Администрирование серверов",
    "database-management": "Базы данных",
    "technical-support": "Техподдержка",
    "other": "Другое",
}


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


@dataclass(slots=True)
class Account:
    id: int
    login: str
    role: str
    telegram_id: int | None
    display_name: str | None
    active: bool
    notify: bool

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def can_edit(self) -> bool:
        """Статусы заявок меняют админы и операторы, наблюдатели только смотрят."""
        return self.role in {"admin", "operator"}


@dataclass(slots=True)
class Lead:
    public_id: str
    name: str
    contact: str
    email: str | None
    direction: str
    description: str
    budget: str | None
    deadline: str | None
    source: str
    page: str | None
    status: str
    created_at: datetime

    @property
    def direction_label(self) -> str:
        return DIRECTION_LABELS.get(self.direction, self.direction)

    @property
    def status_label(self) -> str:
        return LEAD_STATUS_LABELS.get(self.status, self.status)
