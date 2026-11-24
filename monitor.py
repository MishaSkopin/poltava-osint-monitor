import os
import time
import asyncio
from datetime import datetime, timedelta, timezone
import requests
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import MsgIdInvalidError
from openai import OpenAI

API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
SESSION_STRING = os.environ["TG_SESSION_STRING"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
TARGET_CHAT_ID = os.environ["TARGET_CHAT_ID"]

CHANNELS = [
    "@truexapoltava",
    "@poltava_to",
]

HOURS_BACK = 3
MAX_COMMENTS_PER_POST = 150

SYSTEM_PROMPT = """
Ти — професійний OSINT-аналітик моніторингу суспільно-політичної та інфраструктурної ситуації в Полтавській області.
Твоє завдання — проаналізувати надані пости з Telegram-каналів та коментарі користувачів під ними, виявити реальні кризові, негативні або конфліктні сигнали (зокрема негатив щодо влади) та сформувати структурований аналітичний звіт.

КРИТЕРІЇ ВІДБОРУ ("ПОГАНИХ" / КРИЗОВИХ ТА НЕГАТИВНИХ СИГНАЛІВ):
- Негатив, критика, обурення або звинувачення на адресу влади (міської/сільської/обласної рад, мерії, ОВА, посадовців, депутатів, держустанов, комунальників): бездіяльність, провал рішень, підозри в корупції/розпилах/кумівстві, нецільові витрати бюджету, кадровий/політичний скандал, конфлікти з громадою або активістами.
- Сильні негативні настрої та критика влади в коментарях користувачів (навіть якщо сам пост поданий нейтрально або сухо, але в коментарях люди масово критикують владу чи рішення чиновників щодо Полтавщини).
- Загрози стихійних перекриттів доріг, мітингів, протестів, блокувань.
- Критичні проблеми з електропостачанням (ГПВ/ГАВ, масові скарги на несправедливі відключення, аварії), водою, теплом, газом.
- Зупинка критичних підприємств, транспорту, надзвичайні події.
- Ігноруй звичайну рекламу, побутовий спам, дрібні ДТП без резонансу та загальноукраїнські новини без прив'язки до Полтавщини.

ПРАВИЛА АНАЛІЗУ:
1. Спирайся ВИКЛЮЧНО на надані пости та коментарі. Нічого не вигадуй.
2. Обов'язково аналізуй коментарі: шукай у них реальні настрої людей, ставлення до влади/посадовців, конкретні адреси/черги/населені пункти, заклики до дій та показові цитати.
3. Якщо критичних або значущих негативних сигналів за цей період НЕ виявлено — поверни рівно одне слово: NO_SIGNALS.
4. Якщо сигнали є — оформи звіт чітко у такому форматі (без зайвих вступів):

🚨 OSINT-сигнал: Полтавська область — [коротка суть загрози/проблеми/негативу] ([дата])
• Локація ризику: [район, місто/село, траса або об'єкт]
• Джерело фіксації: [Назва каналу/чату (@username), проаналізовано X+ живих коментарів]
• Суть сигналу: [Конкретний опис: що сталося або що готується, кого/що критикують, час фіксації, пряма показова цитата з коментарів чи посту в лапках «...»]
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


def analyze_with_groq(raw_data: str) -> str:
    if not raw_data.strip():
        return "NO_SIGNALS"

    trimmed_data = raw_data[:18000]

    client = OpenAI(
        api_key=GROQ_API_KEY,
        base_url="https://api.groq.com/openai/v1",
    )

    # Спробуємо дізнатися актуальні доступні моделі в Groq
    models_to_try = []
    try:
        available = client.models.list()
        ids = [m.id for m in available.data if getattr(m, "id", None)]
        print("Моделі в Groq:", ids[:15])
        for preferred in [
            "llama-3.3-70b-versatile",
            "llama-3.1-8b-instant",
            "qwen/qwen3-32b",
            "openai/gpt-oss-120b",
        ]:
            if preferred in ids:
                models_to_try.append(preferred)
        for mid in ids:
            if mid not in models_to_try and ("llama" in mid or "qwen" in mid or "gpt" in mid):
                models_to_try.append(mid)
    except Exception as e:
        print(f"Не вдалося отримати список моделей Groq: {e}")

    if not models_to_try:
        models_to_try = ["llama-3.3-70b-versatile", "llama-3.1-8b-instant"]

    last_error = None
    for model_name in models_to_try[:4]:
        try:
            print(f"Аналізуємо через Groq ({model_name})...")
            resp = client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": f"Ось зібрані пости та коментарі за останні {HOURS_BACK} год. Проаналізуй їх:\n\n{trimmed_data}",
                    },
                ],
                temperature=0.2,
            )
            return (resp.choices[0].message.content or "").strip()
        except Exception as e:
            print(f"Помилка на моделі {model_name}: {e}")
            last_error = e
            time.sleep(2)

    raise RuntimeError(f"Groq не відповів. Остання помилка: {last_error}")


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

    print("2. Аналіз через Groq...")
    report = analyze_with_groq(raw_data)

    if report == "NO_SIGNALS" or "NO_SIGNALS" in report:
        print("Критичних негативних сигналів не виявлено. Повідомлення не надсилається.")
        return

    print("3. Відправка звіту в Telegram...")
    send_telegram_message(report)
    print("Готово!")


if __name__ == "__main__":
    asyncio.run(main())
