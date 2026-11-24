import os
import asyncio
from datetime import datetime, timedelta, timezone
import requests
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import MsgIdInvalidError
from google import genai
from google.genai import types
import time

API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
SESSION_STRING = os.environ["TG_SESSION_STRING"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
TARGET_CHAT_ID = os.environ["TARGET_CHAT_ID"]

# Сюди вписуй канали або відкриті чати для моніторингу (обов'язково в лапках і через кому)
CHANNELS = [
    "@ssternenko",
    # приклад: "@інший_канал_полтави",
]

HOURS_BACK = 3
MAX_COMMENTS_PER_POST = 150

SYSTEM_PROMPT = """
Ти — професійний OSINT-аналітик моніторингу суспільно-політичної та інфраструктурної ситуації в Полтавській області.
Твоє завдання — проаналізувати надані пости з Telegram-каналів та коментарі користувачів під ними, виявити реальні кризові, негативні або конфліктні сигнали та сформувати структурований аналітичний звіт.

КРИТЕРІЇ ВІДБОРУ ("ПОГАНИХ" / КРИЗОВИХ СИГНАЛІВ):
- Загрози стихійних перекриттів доріг, мітингів, протестів, блокувань.
- Критичні проблеми з електропостачанням (ГПВ/ГАВ, масові скарги на несправедливі відключення, аварії), водою, теплом, газом.
- Зупинка критичних підприємств, транспорту, надзвичайні події, резонансні корупційні скандали або гострі конфлікти громади з владою/комунальниками.
- Ігноруй звичайну рекламу, побутовий спам, дрібні ДТП без резонансу.

ПРАВИЛА АНАЛІЗУ:
1. Спирайся ВИКЛЮЧНО на надані пости та коментарі. Нічого не вигадуй.
2. Обов'язково аналізуй коментарі: шукай у них реальні настрої людей, конкретні адреси/черги/населені пункти, заклики до дій та показові цитати.
3. Якщо критичних або значущих негативних сигналів за цей період НЕ виявлено — поверни рівно одне слово: NO_SIGNALS.
4. Якщо сигнали є — оформи звіт чітко у такому форматі (без зайвих вступів):

🚨 OSINT-сигнал: [коротка суть загрози/проблеми] ([дата])
• Локація ризику: [район, місто/село, траса або об'єкт]
• Джерело фіксації: [Назва каналу/чату (@username), проаналізовано X+ живих коментарів]
• Суть сигналу: [Конкретний опис: що сталося або що готується, час фіксації, пряма показова цитата з коментарів чи посту в лапках «...»]
• Причина соціальної напруги: [Аналіз першопричин на основі скарг мешканців у коментарях та контексту подій]

(Якщо сигналів декілька — розділи їх порожнім рядком та лінією ---).
"""


async def collect_telegram_data() -> str:
    cutoff_time = datetime.now(timezone.utc) - timedelta(hours=HOURS_BACK)
    collected_blocks = []

    async with TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH) as client:
        for channel in CHANNELS:
            try:
                entity = await client.get_entity(channel)
                channel_title = getattr(entity, "title", channel)
                channel_username = f"@{entity.username}" if getattr(entity, "username", None) else channel

                async for message in client.iter_messages(entity, limit=25):
                    if message.date < cutoff_time:
                        break
                    if not message.text:
                        continue

                    post_time_local = message.date.astimezone(timezone(timedelta(hours=2))).strftime("%d.%m %H:%M")
                    comments_list = []

                    if message.replies and message.replies.replies > 0:
                        try:
                            async for reply in client.iter_messages(
                                entity,
                                reply_to=message.id,
                                limit=MAX_COMMENTS_PER_POST
                            ):
                                if reply.text:
                                    r_time = reply.date.astimezone(timezone(timedelta(hours=2))).strftime("%H:%M")
                                    clean_text = reply.text.replace("\n", " ").strip()
                                    comments_list.append(f"[{r_time}] {clean_text}")
                        except MsgIdInvalidError:
                            pass
                        except Exception as e:
                            print(f"Помилка читання коментарів до посту {message.id} у {channel}: {e}")

                        await asyncio.sleep(1.5)

                    block = (
                        f"=== ДЖЕРЕЛО: {channel_title} ({channel_username}) | Час посту: {post_time_local} ===\n"
                        f"ТЕКСТ ПОСТУ:\n{message.text}\n"
                        f"КОМЕНТАРІ ({len(comments_list)} шт.):\n"
                        + ("\n".join(comments_list) if comments_list else "Коментарі відсутні.")
                        + "\n"
                    )
                    collected_blocks.append(block)

            except Exception as e:
                print(f"Помилка обробки каналу {channel}: {e}")

    return "\n".join(collected_blocks)


def analyze_with_gemini(raw_data: str) -> str:
    if not raw_data.strip():
        return "NO_SIGNALS"

    client = genai.Client(api_key=GEMINI_API_KEY)
    models_to_try = [
        "gemini-3.8-flash",
        "gemini-3.8-flash-lite",
        "gemini-2.5-flash-lite",
    ]

    for model_name in models_to_try:
        for attempt in range(1, 3):
            try:
                print(f"Пробуємо модель {model_name} (спроба {attempt})...")
                response = client.models.generate_content(
                    model=model_name,
                    contents=f"Ось зібрані пости та коментарі за останні {HOURS_BACK} год. Проаналізуй їх:\n\n{raw_data}",
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_PROMPT,
                        temperature=0.2,
                    ),
                )
                return response.text.strip()
            except Exception as e:
                err_str = str(e)
                is_retryable = (
                    "503" in err_str
                    or "UNAVAILABLE" in err_str
                    or "429" in err_str
                    or "404" in err_str
                    or "NOT_FOUND" in err_str
                )
                print(f"Модель {model_name} не відповіла ({err_str[:120]}...)")
                if is_retryable:
                    time.sleep(5)
                    continue
                raise

    raise RuntimeError("Усі моделі тимчасово недоступні (503/429/404). Спробуй запуск через кілька хвилин.")


def send_telegram_message(text: str):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    for i in range(0, len(text), 4000):
        chunk = text[i : i + 4000]
        payload = {
            "chat_id": TARGET_CHAT_ID,
            "text": chunk,
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=15)
        resp.raise_for_status()


async def main():
    print("1. Збір постів та коментарів...")
    raw_data = await collect_telegram_data()
    print(f"Зібрано символів даних: {len(raw_data)}")

    if not raw_data:
        print("Нових постів не знайдено.")
        return

    print("2. Аналіз через Gemini...")
    report = analyze_with_gemini(raw_data)

    if report == "NO_SIGNALS" or "NO_SIGNALS" in report:
        print("Критичних негативних сигналів не виявлено. Повідомлення не надсилається.")
        return

    print("3. Відправка звіту в Telegram...")
    send_telegram_message(report)
    print("Готово!")


if __name__ == "__main__":
    asyncio.run(main())
