#!/usr/bin/env python3
"""
OSINT Monitor — Полтавська область
Telegram channels → Groq (openai/gpt-oss-120b) → Telegram Bot
"""

import asyncio
import json
import os
import re
import sys
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from pathlib import Path

import requests
from groq import Groq, RateLimitError
from telethon import TelegramClient
from telethon.errors import UserAlreadyParticipantError
from telethon.sessions import StringSession
from telethon.tl.functions.messages import CheckChatInviteRequest, ImportChatInviteRequest


# ============================================================
# НАЛАШТУВАННЯ
# ============================================================

def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        print(f"❌ Відсутня обов'язкова змінна середовища: {name}")
        sys.exit(1)
    return value


API_ID = int(require_env("TG_API_ID"))
API_HASH = require_env("TG_API_HASH")
SESSION_STRING = require_env("TG_SESSION_STRING")
GROQ_API_KEY = require_env("GROQ_API_KEY")
BOT_TOKEN = require_env("BOT_TOKEN")
TARGET_CHAT_ID = require_env("TARGET_CHAT_ID")

CHANNELS = [
    # Полтава
    "@truexapoltava",
    "@region_poltava_syrena",
    "@ppo_energy_poltava",
    "@poltava_pvp",
    "@poltava_tvoya",
    "@times_poltava",
    "@poltava91",
    "@suspilnepoltava",
    "@poltava20",
    "@fontan1000000",
    "@poltava_insider",
    "@v_plt",
    "@poltava_to",
    "@my_gotovi_poltava",
    "@huevajapoltava",
    "@typical_poltava",
    "@my_poltava_news",
    "@StoyakKukobi",
    "@pl_zmist",
    "@polltava0532ua",
    "@Shlyapa_Poltava",
    "@traliknaognivku",
    "@Poltava_novunu",
    "@poltavawave",
    "@CommandantPoltava",

    # Лубни
    "@mo3ambik",
    "@moilubny",
    "@lybnygde",
    "@lybnusvitlo",
    "@lubny_ua",

    # Кременчук
    "@h_kremenchug",
    "@ok_kremen",
    "@kremenchugtruexa",
    "@treeshkremik",
    "@telegraf_kremenchuk",
    "@joker_kremen",
    "@kgua_news",
    "@krementoday",
    "@vizittelevision",

    # Кременчуцький район / Глобине
    "@gromada_best",
    "@globine1",

    # Гадяч
    "@Hadiach_telegram",
    "@hadiach_city",

    # Миргород
    "@mirgorodlive",
    "@myrhorodtown",
    "@mirgorod_online",
    "@myghorodnewshub",
    "@mirgorod36",
]

HOURS_BACK = 1
MAX_SEEN_IDS = 5000
SENT_SIGNALS_WINDOW_HOURS = 48
MAX_SENT_SIGNALS = 300

# Файли стану лежать поруч зі скриптом (працює і локально, і на GHA)
BASE_DIR = Path(__file__).resolve().parent
SEEN_FILE = BASE_DIR / "seen_posts.json"
SUBSCRIBERS_FILE = BASE_DIR / "subscribers.json"
SENT_SIGNALS_FILE = BASE_DIR / "sent_signals.json"

MODEL = "openai/gpt-oss-120b"

# Консервативні ліміти під free-tier Groq (~8k TPM)
TPM_LIMIT = 5800
MAX_CHARS_PER_BATCH = 3800
MAX_OUTPUT_TOKENS_PER_BATCH = 2200
MAX_RETRIES = 5

POST_SIMILARITY_THRESHOLD = 0.72
SIGNAL_SIMILARITY_THRESHOLD = 0.70

WELCOME_TEXT = (
    "👋 Вітаю! Це бот моніторингу кризових та резонансних подій Полтавщини.\n\n"
    "Що сюди потрапляє:\n"
    "🔴 Високий рівень — гострі конфлікти, корупційні скандали, масові протести, серйозні аварії та реальні наслідки влучань.\n"
    "🟡 Середній рівень — суспільна напруга, локальні проблеми та гучні скарги в мережі.\n\n"
    "❌ Повітряні тривоги, рух БпЛА та планові відключення світла сюди не потрапляють — лише критично важливе + живі цитати з коментарів.\n\n"
    "🗺 У нижньому меню доступна інтерактивна Медіакарта Полтавщини — натисни кнопку, щоб відкрити мапу
