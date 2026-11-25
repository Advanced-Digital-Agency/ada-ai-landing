"""Конфигурация Telegram-бота. Все значения читаются из окружения.

Сервис работает в двух режимах:
* полный — задан BOT_TOKEN, идёт long polling Telegram;
* degraded — токена нет: заявки принимаются и складываются в SQLite,
  рассылка начнётся автоматически, как только токен появится в env.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Telegram ---
    bot_token: str = ""
    # Владельцы бота: доступ без логина, полные права. Через запятую.
    bot_owner_ids: str = ""

    # --- Хранилище ---
    bot_db_path: str = "./data/bot.db"

    # --- Внутренний HTTP для заявок от сайта ---
    # Наружу порт не публикуется: только сеть docker compose.
    bot_intake_host: str = "0.0.0.0"
    bot_intake_port: int = 8081
    bot_intake_secret: str = ""
    bot_intake_clock_skew_seconds: int = 300
    bot_intake_max_bytes: int = 32_000

    # --- API сайта (смена статусов заявок) ---
    ada_api_url: str = "http://backend:8000"
    admin_token: str = ""
    ada_timeout_seconds: float = 8.0

    # --- Учётные записи ---
    # Логин и пароль админ-панели: вход командой /admin, данные только из env.
    bot_admin_login: str = ""
    bot_admin_password: str = ""
    bot_session_ttl_days: int = 30
    bot_login_max_attempts: int = 5
    bot_login_lock_seconds: int = 900

    # --- Доставка ---
    bot_notify_interval_seconds: int = 60
    bot_notify_batch_size: int = 20

    # --- Логи ---
    log_level: str = "INFO"

    @property
    def owner_id_list(self) -> frozenset[int]:
        ids: set[int] = set()
        for chunk in self.bot_owner_ids.replace(";", ",").split(","):
            chunk = chunk.strip()
            if chunk.lstrip("-").isdigit():
                ids.add(int(chunk))
        return frozenset(ids)

    @property
    def bot_configured(self) -> bool:
        return bool(self.bot_token.strip())

    @property
    def intake_configured(self) -> bool:
        return bool(self.bot_intake_secret)

    @property
    def backend_status_sync_enabled(self) -> bool:
        return bool(self.ada_api_url and self.admin_token)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
