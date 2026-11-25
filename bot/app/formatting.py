"""Тексты и клавиатуры сообщений бота."""

from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.models import (
    LEAD_STATUS_LABELS,
    ROLE_LABELS,
    STATUS_BUTTONS,
    Account,
    Lead,
)

MSK = timezone(timedelta(hours=3))
STATUS_PREFIX = "<b>Статус:</b>"


def escape(value: object) -> str:
    return html.escape(str(value), quote=False)


def format_dt(value: datetime) -> str:
    return value.astimezone(MSK).strftime("%d.%m.%Y %H:%M МСК")


def format_lead(lead: Lead) -> str:
    description = lead.description.strip()
    if len(description) > 1200:
        description = description[:1200].rstrip() + "…"

    lines = [
        f"<b>{lead.status_label} заявка</b> <code>{escape(lead.public_id)}</code>",
        "",
        f"<b>Имя:</b> {escape(lead.name)}",
        f"<b>Контакт:</b> {escape(lead.contact)}",
    ]
    if lead.email:
        lines.append(f"<b>Email:</b> {escape(lead.email)}")
    lines += [
        f"<b>Направление:</b> {escape(lead.direction_label)}",
        "",
        f"<b>Задача:</b>\n{escape(description)}",
    ]
    if lead.budget:
        lines.append(f"<b>Бюджет:</b> {escape(lead.budget)}")
    if lead.deadline:
        lines.append(f"<b>Сроки:</b> {escape(lead.deadline)}")
    if lead.page:
        lines.append(f"<b>Страница:</b> {escape(lead.page)}")
    lines += [
        f"<b>Источник:</b> {escape(lead.source)}",
        f"<b>Создана:</b> {format_dt(lead.created_at)}",
        "",
        f"{STATUS_PREFIX} {lead.status_label}",
    ]
    return "\n".join(lines)


def apply_status(text: str, status: str) -> str:
    """Меняет последнюю строку со статусом, не перерисовывая всё сообщение."""
    label = LEAD_STATUS_LABELS.get(status, status)
    lines = [line for line in text.split("\n") if not line.startswith(STATUS_PREFIX)]
    while lines and lines[-1] == "":
        lines.pop()
    lines += ["", f"{STATUS_PREFIX} {label}"]
    return "\n".join(lines)


def status_keyboard(public_id: str, current: str) -> InlineKeyboardMarkup:
    buttons = []
    for status, label in STATUS_BUTTONS:
        mark = "✓ " if status == current else ""
        buttons.append(
            InlineKeyboardButton(
                text=f"{mark}{label}", callback_data=f"st:{status}:{public_id}"
            )
        )
    return InlineKeyboardMarkup(
        inline_keyboard=[buttons[:2], buttons[2:]]
    )


def format_lead_list(leads: list[Lead], status: str | None) -> str:
    if not leads:
        suffix = f" со статусом «{escape(LEAD_STATUS_LABELS.get(status, status))}»" if status else ""
        return f"Заявок{suffix} пока нет."

    header = "<b>Последние заявки</b>"
    if status:
        header += f" · {escape(LEAD_STATUS_LABELS.get(status, status))}"
    lines = [header, ""]
    for lead in leads:
        lines.append(
            f"{lead.status_label} <code>{escape(lead.public_id)}</code> · "
            f"{format_dt(lead.created_at)}\n"
            f"{escape(lead.name)} — {escape(lead.contact)} · {escape(lead.direction_label)}"
        )
    lines += ["", "Подробности: <code>/lead ADA-XXXXXX</code>"]
    return "\n".join(lines)


def format_stats(counts: dict[str, int]) -> str:
    lines = ["<b>Сводка по заявкам</b>", ""]
    for status in ("new", "in_progress", "contacted", "won", "lost", "spam"):
        lines.append(f"{LEAD_STATUS_LABELS[status]}: {counts.get(status, 0)}")
    lines += ["", f"<b>Всего:</b> {counts.get('total', 0)}"]
    return "\n".join(lines)


def format_whoami(account: Account | None, telegram_id: int, is_owner: bool) -> str:
    if is_owner:
        return (
            f"<b>Владелец бота</b>\nTelegram ID: <code>{telegram_id}</code>\n"
            "Права: полные, вход по логину не нужен."
        )
    if account is None:
        return (
            f"Вы не авторизованы.\nTelegram ID: <code>{telegram_id}</code>\n\n"
            "Вход в админ-панель: /admin"
        )
    return (
        f"<b>{escape(account.display_name or account.login)}</b>\n"
        f"Логин: <code>{escape(account.login)}</code>\n"
        f"Роль: {ROLE_LABELS.get(account.role, account.role)}\n"
        f"Уведомления: {'включены' if account.notify else 'выключены'}"
    )


def format_users(accounts: list[Account], owner_ids: frozenset[int]) -> str:
    if not accounts and not owner_ids:
        return "Аккаунтов пока нет."
    lines = ["<b>Пользователи бота</b>", ""]
    for account in accounts:
        state = "активен" if account.active else "отключён"
        bound = f" · tg {account.telegram_id}" if account.telegram_id else " · не привязан"
        lines.append(
            f"<code>{escape(account.login)}</code> — {ROLE_LABELS.get(account.role, account.role)}, "
            f"{state}{bound}"
        )
    owners = [str(value) for value in sorted(owner_ids)]
    if owners:
        lines += ["", "Владельцы (BOT_OWNER_IDS): " + ", ".join(owners)]
    return "\n".join(lines)


HELP_TEXT = """<b>Что умеет бот</b>

/start — сводка и последние заявки
/leads [статус] — список заявок, например <code>/leads new</code>
/lead ADA-XXXXXX — карточка заявки
/stats — счётчики по статусам
/mute, /unmute — выключить или включить уведомления
/whoami — кто я и какая роль
/logout — выйти из аккаунта

<b>Вход</b>
/admin — вход в админ-панель: бот спросит логин и пароль из env
<code>/login логин пароль</code> — вход по доступу, выданному администратором

<b>Для администраторов</b>
/useradd логин [пароль] — создать доступ (пароль можно не указывать)
/userdel логин — отключить доступ
/useron логин — снова включить доступ
/users — список пользователей
/id — ваш Telegram ID

Статус заявки меняется кнопками под уведомлением и сразу уходит в админку сайта."""
