"""Команды бота: сводка, заявки, вход по логину и паролю, управление доступами."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, ErrorEvent, Message

from app import backend, repo
from app.config import settings
from app.db import Database
from app.formatting import (
    HELP_TEXT,
    apply_status,
    escape,
    format_lead,
    format_lead_list,
    format_stats,
    format_users,
    format_whoami,
    status_keyboard,
)
from app.logging import get_logger
from app.models import LEAD_STATUS_LABELS, LEAD_STATUSES, ROLE_LABELS, Account
from app.security import (
    ValidationError,
    generate_password,
    validate_login,
    validate_password,
)

logger = get_logger(__name__)
router = Router(name="ada")


class AdminLogin(StatesGroup):
    """Двухшаговый вход в админ-панель: логин, затем пароль."""

    login = State()
    password = State()

STATUS_ALIASES = {
    "new": "new",
    "новая": "new",
    "новые": "new",
    "in_progress": "in_progress",
    "progress": "in_progress",
    "работа": "in_progress",
    "в работе": "in_progress",
    "contacted": "contacted",
    "связались": "contacted",
    "won": "won",
    "успех": "won",
    "lost": "lost",
    "отказ": "lost",
    "spam": "spam",
    "спам": "spam",
}


@dataclass(slots=True)
class Viewer:
    telegram_id: int
    account: Account | None
    is_owner: bool

    @property
    def authorized(self) -> bool:
        return self.is_owner or self.account is not None

    @property
    def role(self) -> str | None:
        if self.is_owner:
            return "admin"
        return self.account.role if self.account else None

    @property
    def can_edit(self) -> bool:
        return self.is_owner or bool(self.account and self.account.can_edit)

    @property
    def can_admin(self) -> bool:
        return self.is_owner or bool(self.account and self.account.is_admin)

    @property
    def notify(self) -> bool:
        return True if self.is_owner else bool(self.account and self.account.notify)


async def resolve_viewer(db: Database, telegram_id: int) -> Viewer:
    if telegram_id in settings.owner_id_list:
        return Viewer(telegram_id, await repo.get_account_by_telegram(db, telegram_id), True)
    return Viewer(telegram_id, await repo.get_session_account(db, telegram_id), False)


def parse_status(raw: str | None) -> str | None:
    if not raw:
        return None
    return STATUS_ALIASES.get(raw.strip().lower())


async def _require_auth(message: Message, db: Database) -> Viewer | None:
    viewer = await resolve_viewer(db, message.from_user.id if message.from_user else 0)
    if not viewer.authorized:
        await message.answer(
            "Сначала войдите в админ-панель: /admin\n"
            "Нет доступа — попросите администратора добавить вас командой /useradd."
        )
        return None
    return viewer


def _display_name(message: Message) -> str:
    user = message.from_user
    if user is None:
        return "—"
    return " ".join(part for part in (user.full_name, f"@{user.username}" if user.username else "") if part)


@router.message(CommandStart())
async def cmd_start(message: Message, db: Database) -> None:
    viewer = await resolve_viewer(db, message.from_user.id if message.from_user else 0)
    if not viewer.authorized:
        accounts = await repo.count_accounts(db)
        hint = (
            "Пока аккаунтов нет. Первый администратор создаётся командой в консоли:\n"
            "<code>python -m app.cli create-admin логин</code>"
            if accounts == 0
            else "Доступ выдаёт администратор командой <code>/useradd логин</code>."
        )
        await message.answer(
            "Привет! Это бот заявок ADA.\n\n"
            f"Ваш Telegram ID: <code>{viewer.telegram_id}</code>\n\n"
            f"Вход в админ-панель: /admin\n{hint}\n\n/help — все команды"
        )
        return

    counts = await repo.lead_counts(db)
    leads = await repo.list_leads(db, limit=5)
    name = viewer.account.display_name if viewer.account else "владелец"
    await message.answer(
        f"<b>{escape(name)}, привет!</b>\n\n{format_stats(counts)}",
    )
    if leads:
        await message.answer(format_lead_list(leads, None))


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(HELP_TEXT)


@router.message(Command("id"))
async def cmd_id(message: Message) -> None:
    user = message.from_user
    if user is None:
        return
    username = f"@{user.username}" if user.username else "без username"
    await message.answer(
        f"Telegram ID: <code>{user.id}</code>\nИмя: {escape(user.full_name)} ({escape(username)})"
    )


def _admin_login_configured() -> bool:
    return bool(settings.bot_admin_login.strip() and settings.bot_admin_password)


async def _notify_locked(message: Message, db: Database, telegram_id: int) -> bool:
    locked_until = await repo.login_lock(db, telegram_id)
    if locked_until is None:
        return False
    remaining = int((locked_until - datetime.now(UTC)).total_seconds())
    minutes = max(1, (remaining + 59) // 60)
    await message.answer(f"Слишком много попыток. Повторите через ~{minutes} мин.")
    return True


@router.message(Command("admin", "panel"))
async def cmd_admin(message: Message, state: FSMContext, db: Database) -> None:
    """Вход в админ-панель: команда, затем логин и пароль из env."""
    if not _admin_login_configured():
        await message.answer(
            "Вход в админ-панель не настроен: задайте <code>BOT_ADMIN_LOGIN</code> и "
            "<code>BOT_ADMIN_PASSWORD</code> в .env и перезапустите бота."
        )
        return

    telegram_id = message.from_user.id if message.from_user else 0
    viewer = await resolve_viewer(db, telegram_id)
    if viewer.is_owner or (
        viewer.account is not None
        and viewer.account.login.lower() == settings.bot_admin_login.strip().lower()
    ):
        await message.answer(
            "Вы уже вошли в админ-панель.\n\n/leads — заявки, /stats — сводка, /help — команды"
        )
        return

    if await _notify_locked(message, db, telegram_id):
        return

    await state.clear()
    await state.set_state(AdminLogin.login)
    await message.answer(
        "🔐 <b>Вход в админ-панель</b>\n\nОтправьте логин сообщением.\n"
        "Отменить: /cancel"
    )


@router.message(AdminLogin.login, F.text)
async def admin_login_step(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if text.startswith("/"):
        await state.clear()
        await message.answer("Вход отменён. Начать заново: /admin")
        return

    await state.update_data(login=text)
    await state.set_state(AdminLogin.password)
    await message.answer("Теперь пароль. Сообщение с паролем бот удалит.")


@router.message(AdminLogin.password, F.text)
async def admin_password_step(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    await state.clear()

    password = (message.text or "").strip()
    if password.startswith("/"):
        await message.answer("Вход отменён. Начать заново: /admin")
        return

    login = str(data.get("login", "")).strip()
    telegram_id = message.from_user.id if message.from_user else 0

    try:
        await message.delete()
    except Exception:  # noqa: BLE001 - удаление сообщения с паролем не критично
        pass

    if await _notify_locked(message, db, telegram_id):
        return

    expected_login = settings.bot_admin_login.strip()
    account = (
        await repo.authenticate(db, expected_login, password)
        if login.lower() == expected_login.lower()
        else None
    )
    if account is None:
        locked = await repo.register_failure(
            db,
            telegram_id,
            max_attempts=settings.bot_login_max_attempts,
            lock_seconds=settings.bot_login_lock_seconds,
        )
        await repo.audit(db, action="admin_login_failed", telegram_id=telegram_id)
        await message.answer(
            "Неверный логин или пароль. Вход заблокирован на 15 минут."
            if locked is not None
            else "Неверный логин или пароль. Ещё раз: /admin"
        )
        return

    await repo.bind_admin_telegram(db, account.id, telegram_id)
    await repo.create_session(db, telegram_id, account.id, settings.bot_session_ttl_days)
    await repo.clear_failures(db, telegram_id)
    await repo.touch_login(db, account.id)
    await repo.audit(db, action="admin_login_ok", telegram_id=telegram_id, account_id=account.id)

    logger.info("admin_login", extra={"event": "auth", "telegram_id": telegram_id})

    counts = await repo.lead_counts(db)
    leads = await repo.list_leads(db, limit=5)
    await message.answer(
        "✅ <b>Вы вошли в админ-панель</b>\n\n"
        f"{format_stats(counts)}\n\nНовые заявки будут приходить сюда. Команды: /help",
    )
    if leads:
        await message.answer(format_lead_list(leads, None))


@router.message(Command("login"))
async def cmd_login(message: Message, command: CommandObject, db: Database) -> None:
    viewer = await resolve_viewer(db, message.from_user.id if message.from_user else 0)
    if viewer.is_owner:
        await message.answer("Вы владелец бота — вход по логину не нужен.")
        return

    if viewer.account is not None:
        await message.answer(
            f"Вы уже вошли как <code>{escape(viewer.account.login)}</code>. "
            "Сменить аккаунт: /logout, затем /login."
        )
        return

    parts = (command.args or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Формат: <code>/login логин пароль</code>")
        return

    login, password = parts[0].strip(), parts[1].strip()

    locked_until = await repo.login_lock(db, message.from_user.id)
    if locked_until is not None:
        remaining = int((locked_until - datetime.now(UTC)).total_seconds())
        minutes = max(1, (remaining + 59) // 60)
        await message.answer(f"Слишком много попыток. Повторите через ~{minutes} мин.")
        return

    account = await repo.authenticate(db, login, password)
    if account is None:
        locked = await repo.register_failure(
            db,
            message.from_user.id,
            max_attempts=settings.bot_login_max_attempts,
            lock_seconds=settings.bot_login_lock_seconds,
        )
        await repo.audit(
            db, action="login_failed", telegram_id=message.from_user.id, account_id=account.id if account else None
        )
        if locked is not None:
            await message.answer("Неверные данные. Вход заблокирован на 15 минут.")
        else:
            await message.answer("Неверный логин или пароль.")
        return

    telegram_id = message.from_user.id
    if account.telegram_id is not None and account.telegram_id != telegram_id:
        await message.answer(
            "Этот аккаунт уже привязан к другому Telegram. "
            "Попросите администратора отвязать или создать новый."
        )
        return

    if account.telegram_id is None:
        try:
            await repo.bind_telegram(db, account.id, telegram_id)
        except repo.DuplicateAccount:
            await message.answer("Этот Telegram уже привязан к другому аккаунту.")
            return

    await repo.create_session(db, telegram_id, account.id, settings.bot_session_ttl_days)
    await repo.clear_failures(db, telegram_id)
    await repo.touch_login(db, account.id)
    await repo.audit(db, action="login_ok", telegram_id=telegram_id, account_id=account.id)

    try:
        await message.delete()
    except Exception:  # noqa: BLE001 - удаление сообщения с паролем не критично
        pass

    await message.answer(
        f"Готово, вы вошли как <b>{escape(account.login)}</b> "
        f"({ROLE_LABELS.get(account.role, account.role)}).\nПоследние заявки: /leads"
    )


@router.message(Command("logout"))
async def cmd_logout(message: Message, db: Database) -> None:
    viewer = await resolve_viewer(db, message.from_user.id if message.from_user else 0)
    if viewer.is_owner:
        await message.answer("У владельца нет сессии — выход не нужен.")
        return
    removed = await repo.delete_session(db, message.from_user.id)
    if removed:
        await repo.audit(db, action="logout", telegram_id=message.from_user.id)
        await message.answer("Вы вышли из аккаунта.")
    else:
        await message.answer("Вы и так не авторизованы.")


@router.message(Command("whoami"))
async def cmd_whoami(message: Message, db: Database) -> None:
    viewer = await resolve_viewer(db, message.from_user.id if message.from_user else 0)
    await message.answer(format_whoami(viewer.account, viewer.telegram_id, viewer.is_owner))


@router.message(Command("leads"))
async def cmd_leads(message: Message, command: CommandObject, db: Database) -> None:
    viewer = await _require_auth(message, db)
    if viewer is None:
        return

    args = (command.args or "").split()
    status: str | None = None
    limit = 10

    for arg in args:
        if arg.isdigit():
            limit = max(1, min(int(arg), 20))
            continue
        parsed = parse_status(arg)
        if parsed is None:
            await message.answer(
                "Неизвестный статус. Варианты: "
                "<code>new</code>, <code>in_progress</code>, <code>contacted</code>, "
                "<code>won</code>, <code>lost</code>, <code>spam</code>."
            )
            return
        status = parsed

    leads = await repo.list_leads(db, status=status, limit=limit)
    await message.answer(format_lead_list(leads, status))


@router.message(Command("lead"))
async def cmd_lead(message: Message, command: CommandObject, db: Database) -> None:
    viewer = await _require_auth(message, db)
    if viewer is None:
        return

    public_id = (command.args or "").strip().upper()
    if not public_id:
        await message.answer("Формат: <code>/lead ADA-XXXXXX</code>")
        return

    lead = await repo.get_lead(db, public_id)
    if lead is None:
        await message.answer("Заявка не найдена.")
        return

    await message.answer(
        format_lead(lead),
        reply_markup=status_keyboard(lead.public_id, lead.status),
    )


@router.message(Command("stats"))
async def cmd_stats(message: Message, db: Database) -> None:
    viewer = await _require_auth(message, db)
    if viewer is None:
        return
    await message.answer(format_stats(await repo.lead_counts(db)))


@router.message(Command("mute"))
async def cmd_mute(message: Message, db: Database) -> None:
    viewer = await resolve_viewer(db, message.from_user.id if message.from_user else 0)
    if viewer.is_owner:
        await message.answer("Владелец получает заявки всегда: отключить нельзя.")
        return
    if viewer.account is None:
        await message.answer("Сначала войдите: /login логин пароль")
        return
    await repo.set_notify(db, viewer.account.id, False)
    await repo.audit(db, action="notify_off", telegram_id=viewer.telegram_id, account_id=viewer.account.id)
    await message.answer("Уведомления выключены. Включить: /unmute")


@router.message(Command("unmute"))
async def cmd_unmute(message: Message, db: Database) -> None:
    viewer = await resolve_viewer(db, message.from_user.id if message.from_user else 0)
    if viewer.is_owner:
        await message.answer("Владелец и так получает все заявки.")
        return
    if viewer.account is None:
        await message.answer("Сначала войдите: /login логин пароль")
        return
    await repo.set_notify(db, viewer.account.id, True)
    await repo.audit(db, action="notify_on", telegram_id=viewer.telegram_id, account_id=viewer.account.id)
    await message.answer("Уведомления включены.")


@router.message(Command("users"))
async def cmd_users(message: Message, db: Database) -> None:
    viewer = await _require_auth(message, db)
    if viewer is None:
        return
    if not viewer.can_admin:
        await message.answer("Недостаточно прав: нужна роль администратора.")
        return
    await message.answer(format_users(await repo.list_accounts(db), settings.owner_id_list))


@router.message(Command("useradd"))
async def cmd_useradd(
    message: Message, command: CommandObject, db: Database, bot: Bot
) -> None:
    viewer = await _require_auth(message, db)
    if viewer is None:
        return
    if not viewer.can_admin:
        await message.answer("Недостаточно прав: нужна роль администратора.")
        return

    parts = (command.args or "").split(maxsplit=1)
    if not parts:
        await message.answer("Формат: <code>/useradd логин [пароль]</code>")
        return

    try:
        login = validate_login(parts[0])
        password = validate_password(parts[1]) if len(parts) > 1 else generate_password()
    except ValidationError as exc:
        await message.answer(escape(exc))
        return

    try:
        account = await repo.create_account(db, login=login, password=password, role="operator")
    except repo.DuplicateAccount:
        await message.answer("Такой логин уже занят.")
        return

    await repo.audit(
        db,
        action="account_created",
        telegram_id=viewer.telegram_id,
        account_id=viewer.account.id if viewer.account else None,
    )

    credentials = (
        f"<b>Доступ создан</b>\n"
        f"Логин: <code>{escape(account.login)}</code>\n"
        f"Пароль: <code>{escape(password)}</code>\n\n"
        "Передайте данные сотруднику лично и удалите это сообщение.\n"
        "Вход в боте: <code>/login логин пароль</code>"
    )
    try:
        await bot.send_message(viewer.telegram_id, credentials)
        await message.answer("Доступ выдан, логин и пароль отправлены вам в личку.")
    except Exception:  # noqa: BLE001 - чат мог быть закрыт
        await message.answer(credentials)


async def _set_active(message: Message, db: Database, command: CommandObject, active: bool) -> None:
    viewer = await _require_auth(message, db)
    if viewer is None:
        return
    if not viewer.can_admin:
        await message.answer("Недостаточно прав: нужна роль администратора.")
        return

    login = (command.args or "").strip()
    if not login:
        await message.answer("Укажите логин после команды.")
        return
    if viewer.account and viewer.account.login.lower() == login.lower() and not active:
        await message.answer("Нельзя отключить собственный аккаунт.")
        return

    changed = await repo.set_account_active(db, login, active)
    if not changed:
        await message.answer("Аккаунт не найден.")
        return

    await repo.audit(
        db,
        action="account_enabled" if active else "account_disabled",
        telegram_id=viewer.telegram_id,
        account_id=viewer.account.id if viewer.account else None,
    )
    await message.answer(
        f"Аккаунт <code>{escape(login)}</code> {'включён' if active else 'отключён'}."
    )


@router.message(Command("userdel"))
async def cmd_userdel(message: Message, command: CommandObject, db: Database) -> None:
    await _set_active(message, db, command, False)


@router.message(Command("useron"))
async def cmd_useron(message: Message, command: CommandObject, db: Database) -> None:
    await _set_active(message, db, command, True)


@router.callback_query(F.data.startswith("st:"))
async def on_status_button(callback: CallbackQuery, db: Database) -> None:
    if callback.from_user is None or callback.message is None:
        await callback.answer()
        return

    viewer = await resolve_viewer(db, callback.from_user.id)
    if not viewer.authorized:
        await callback.answer("Нужно войти в бота", show_alert=True)
        return
    if not viewer.can_edit:
        await callback.answer("Роль «наблюдатель» не меняет статусы", show_alert=True)
        return

    parts = (callback.data or "").split(":", 2)
    if len(parts) != 3:
        await callback.answer()
        return
    _, status, public_id = parts
    public_id = public_id.upper()

    if status not in LEAD_STATUSES:
        await callback.answer("Неизвестный статус", show_alert=True)
        return

    lead = await repo.get_lead(db, public_id)
    if lead is None:
        await callback.answer("Заявка не найдена", show_alert=True)
        return
    if lead.status == status:
        await callback.answer(f"Уже стоит статус «{LEAD_STATUS_LABELS[status]}»")
        return

    backend_error: str | None = None
    if settings.backend_status_sync_enabled:
        try:
            await backend.update_lead_status(public_id, status)
        except backend.BackendUnavailable as exc:
            backend_error = str(exc)
        except Exception as exc:  # noqa: BLE001 - не роняем обработчик из-за сети
            logger.exception("backend_status_failed", extra={"event": "backend", "lead_id": public_id})
            backend_error = exc.__class__.__name__
        if backend_error is not None:
            await callback.answer(
                f"Сайт не принял изменение: {backend_error}", show_alert=True
            )
            return

    await repo.set_lead_status(db, public_id, status)
    await repo.audit(
        db,
        action="status_changed",
        telegram_id=viewer.telegram_id,
        account_id=viewer.account.id if viewer.account else None,
        lead_id=public_id,
    )

    if callback.message is not None and getattr(callback.message, "text", None):
        try:
            await callback.message.edit_text(
                apply_status(callback.message.text, status),
                reply_markup=status_keyboard(public_id, status),
                disable_web_page_preview=True,
            )
        except Exception:  # noqa: BLE001 - сообщение могло быть изменено
            pass

    suffix = "" if settings.backend_status_sync_enabled else " (только в боте: ADMIN_TOKEN не задан)"
    await callback.answer(f"Статус: {LEAD_STATUS_LABELS[status]}{suffix}")


@router.message(F.text)
async def fallback(message: Message) -> None:
    await message.answer(
        "Не понял команду. Список команд: /help\n"
        "Заявки: /leads · Сводка: /stats"
    )


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    logger.error(
        "handler_failed",
        extra={"event": "handler", "telegram_id": event.update.event_from_user.id if event.update.event_from_user else None},
        exc_info=event.exception,
    )
    return True
