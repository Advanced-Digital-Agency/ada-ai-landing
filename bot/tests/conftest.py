"""Окружение тестов выставляется до импорта настроек."""

from __future__ import annotations

import os

os.environ["BOT_TOKEN"] = ""
os.environ["BOT_OWNER_IDS"] = ""
os.environ["BOT_INTAKE_SECRET"] = "test-intake-secret"
os.environ["BOT_BOOTSTRAP_PASSWORD"] = ""
os.environ["ADMIN_TOKEN"] = ""
os.environ["ADA_API_URL"] = ""
os.environ["LOG_LEVEL"] = "WARNING"
