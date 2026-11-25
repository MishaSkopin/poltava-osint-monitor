import os
import json
import asyncio
from datetime import datetime, timezone, timedelta
import requests
from telethon import TelegramClient
from telethon.sessions import StringSession
from groq import Groq

# Налаштування з GitHub Secrets
API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
SESSION_STRING = os.environ["TG_SESSION_STRING"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
TARGET_CHAT_ID = os.environ["TARGET_CHAT_ID"]

# Канали для моніторингу
CHANNELS = [
    "@truexapoltava",
    "@poltava_to",
]

HOURS_BACK = 12
SEEN_FILE = "seen_posts.json"
MAX_SEEN_IDS = 1000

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


def load_seen_posts() -> list[str]:
    if not os.path.exists(SEEN_FILE):
        return []
    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as e:
        print(f"Помилка читання {SEEN_FILE}: {e}")
        return []


def save_seen_posts(seen_ids: list[str]) -> None:
    try:
        trimmed_ids = seen_ids[-MAX_SEEN_IDS:]
        with open(SEEN_FILE, "w", encoding="utf-8") as f:
            json.dump(trimmed_ids, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"Помилка запису {SEEN_FILE}: {e}")


async def collect_data(seen_set: set[str]) -> tuple[str, list[str]]:
    cutoff_time = datetime.now(timezone.utc) - timedelta(hours=HOURS_BACK)
    collected_blocks = []
    newly_seen_ids = []

    async with TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH) as client:
        for channel in CHANNELS:
            try:
                entity = await client.get_entity(channel)
                channel_title = getattr(entity, "title", channel)
                print(f"Сканування: {channel_title} ({channel})")

                async for message in client.iter_messages(entity, limit=60):
                    if message.date < cutoff_time:
                        break

                    if not message.text:
                        continue

                    post_key = f"{channel}:{message.id}"
                    if post_key in seen_set:
                        continue

                    newly_seen_ids.append(post_key)
                    post_time = message.date.strftime("%Y-%m-%d %H:%M UTC")
                    block = [
                        f"=== КАНАЛ: {channel_title} ({channel}) | ПОСТ ID: {message.id} | ЧАС: {post_time} ===",
                        f"ТЕКСТ ПОСТА:\n{message.text.strip()}",
                    ]

                    comments = []
                    if message.replies and message.replies.replies > 0:
                        try:
                            async for reply in client.iter_messages(entity, reply_to=message.id, limit=30):
                                if reply.text:
                                    clean_reply = reply.text.strip().replace("\n", " ")
                                    if len(clean_reply) > 3:
                                        comments.append(f"- {clean_reply}")
                            await asyncio.sleep(1.5)
                        except Exception as e:
                            print(f"Не вдалося зібрати коментарі для поста {message.id} у {channel}: {e}")

                    if comments:
                        block.append(f"КОМЕНТАРІ ({len(comments)} шт.):\n" + "\n".join(comments))
                    else:
                        block.append("КОМЕНТАРІ: відсутні або закриті.")

                    collected_blocks.append("\n".join(block))

            except Exception as e:
                print(f"Помилка доступу до каналу {channel}: {e}")

    return "\n\n" + ("-" * 40) + "\n\n".join(collected_blocks) if collected_blocks else "", newly_seen_ids


def analyze_with_groq(raw_text: str) -> str:
    client = Groq(api_key=GROQ_API_KEY)
    # Для кирилиці ~8000 символів + системний промпт зазвичай дають ~5500-6500 токенів (ліміт TPM = 8000)
    trimmed_data = raw_text[:8000]

    response = client.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Проаналізуй ці дані з Telegram-каналів Полтавщини:\n\n{trimmed_data}"},
        ],
        temperature=0.2,
        max_tokens=1500,
    )
    return response.choices[0].message.content.strip()


def send_telegram_alert(text: str) -> None:
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    max_len = 4000
    chunks = [text[i:i + max_len] for i in range(0, len(text), max_len)]

    for chunk in chunks:
        payload = {
            "chat_id": TARGET_CHAT_ID,
            "text": chunk,
            "disable_web_page_preview": True,
        }
        resp = requests.post(url, json=payload, timeout=20)
        if not resp.ok:
            print(f"Помилка відправки в Telegram: {resp.status_code} {resp.text}")


async def main():
    seen_list = load_seen_posts()
    seen_set = set(seen_list)
    print(f"Завантажено вже перевірених постів: {len(seen_set)}")

    print("1. Збір нових постів та коментарів...")
    raw_data, newly_seen_ids = await collect_data(seen_set)

    if not raw_data.strip():
        print("Нових постів за останні 12 годин немає.")
        return

    print(f"Зібрано нових постів: {len(newly_seen_ids)} | Символів даних: {len(raw_data)}")

    # Зберігаємо перевірені ID одразу після збору
    updated_seen = seen_list + newly_seen_ids
    save_seen_posts(updated_seen)

    print("2. Аналіз через Groq...")
    result = analyze_with_groq(raw_data)
    print("Результат аналізу:\n", result)

    if result and result != "NO_SIGNALS" and "NO_SIGNALS" not in result[:25]:
        print("3. Відправка звіту в Telegram...")
        send_telegram_alert(result)
    else:
        print("3. Критичних сигналів не виявлено (NO_SIGNALS).")


if __name__ == "__main__":
    asyncio.run(main())
