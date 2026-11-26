import asyncio
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from groq import Groq, RateLimitError
import requests
from telethon import TelegramClient
from telethon.errors import UserAlreadyParticipantError
from telethon.sessions import StringSession
from telethon.tl.functions.messages import CheckChatInviteRequest, ImportChatInviteRequest

# Налаштування з GitHub Secrets
API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
SESSION_STRING = os.environ["TG_SESSION_STRING"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
BOT_TOKEN = os.environ["BOT_TOKEN"]
TARGET_CHAT_ID = os.environ["TARGET_CHAT_ID"]

# 49 публічних Telegram-каналів Полтавської області
CHANNELS = [
    # Полтава (26)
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
    # Лубни (5)
    "@mo3ambik",
    "@moilubny",
    "@lybnygde",
    "@lybnusvitlo",
    "@lubny_ua",
    # Кременчук (9 — без приватних інвайтів)
    "@h_kremenchug",
    "@ok_kremen",
    "@kremenchugtruexa",
    "@treeshkremik",
    "@telegraf_kremenchuk",
    "@joker_kremen",
    "@kgua_news",
    "@krementoday",
    "@vizittelevision",
    # Кременчуцький район / Глобине (2)
    "@gromada_best",
    "@globine1",
    # Гадяч (2)
    "@Hadiach_telegram",
    "@hadiach_city",
    # Миргород (5)
    "@mirgorodlive",
    "@myrhorodtown",
    "@mirgorod_online",
    "@myghorodnewshub",
    "@mirgorod36",
]

HOURS_BACK = 3
SEEN_FILE = "seen_posts.json"
MAX_SEEN_IDS = 5000

# Налаштування темпу та лімітів для Groq (8k TPM / 200k TPD)
SLEEP_BETWEEN_GROQ_CALLS = 22
MAX_GROQ_BATCHES_PER_RUN = 8
MAX_CHARS_PER_BATCH = 7500

# Поріг схожості постів між різними каналами (0.0 .. 1.0)
SIMILARITY_THRESHOLD = 0.72

SYSTEM_PROMPT = """
Ти — професійний OSINT-аналітик моніторингу суспільно-політичної та інфраструктурної ситуації в Полтавській області.
Твоє завдання — проаналізувати надані пости з Telegram-каналів та коментарі користувачів під ними, виявити реальні кризові, негативні або конфліктні сигнали (зокрема негатив щодо влади) та сформувати структурований аналітичний звіт.

КРИТЕРІЇ ВІДБОРУ ("ПОГАНИХ" / КРИЗОВИХ ТА НЕГАТИВНИХ СИГНАЛІВ):
- Негатив, критика, обурення або звинувачення на адресу влади (міської/сільської/обласної рад, мерії, ОВА, посадовців, депутатів, держустанов, комунальників): бездіяльність, провал рішень, підозри в корупції/розпилах/кумівстві, нецільові витрати бюджету, кадровий/політичний скандал, конфлікти з громадою або активістами.
- Сильні негативні настрої та критика влади в коментарях користувачів (навіть якщо сам пост поданий нейтрально або сухо, але в коментарях люди масово критикують владу чи рішення чиновників щодо Полтавщини).
- Загрози стихійних перекриттів доріг, мітингів, протестів, блокувань.
- Критичні проблеми з електропостачанням (ГПВ/ГАВ, масові скарги на несправедливі відключення, аварії), водою, теплом, газом.
- Критичні аварії або масові скарги/обурення щодо електропостачання, води, тепла, газу (НЕ вважай сигналом звичайні щоденні планові графіки ГПВ/ГАВ, якщо під постом немає масового негативу, скарг на несправедливість або аварійної ситуації).
- Ігноруй звичайну рекламу, побутовий спам, дрібні ДТП без резонансу, сухі щоденні графіки відключень світла без скарг/обурення людей та загальноукраїнські новини без прив'язки до Полтавщини.

ПРАВИЛА АНАЛІЗУ:
1. Спирайся ВИКЛЮЧНО на надані пости та коментарі. Нічого не вигадуй.
2. Обов'язково аналізуй коментарі: шукай у них реальні настрої людей, ставлення до влади/посадовців, конкретні адреси/черги/населені пункти, заклики до дій та показові цитати.
3. Якщо критичних або значущих негативних сигналів за цей період НЕ виявлено — поверни рівно одне слово: NO_SIGNALS.
4. Якщо сигнали є — оформи звіт чітко у такому форматі (без зайвих вступів):

🚨 OSINT-сигнал: Полтавська область — [коротка суть загрози/проблеми/негативу] ([дата])
- Локація ризику: [район, місто/село, траса або об'єкт]
- Джерело фіксації: [Усі канали/чати (@username), де зафіксовано пост, проаналізовано X+ живих коментарів]
- Суть сигналу: [Конкретний опис: що сталося або що готується, кого/що критикують, час фіксації, пряма показова цитата з коментарів чи посту в лапках «...»]
- Причина соціальної напруги: [Аналіз першопричин на основі скарг мешканців у коментарях та контексту подій]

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


def normalize_for_dedup(text: str) -> str:
    """Прибирає посилання, згадки, емодзі/пунктуацію та зайві пробіли для порівняння схожості."""
    s = text.lower()
    s = re.sub(r"https?://\S+|t\.me/\S+|@\w+", " ", s)
    s = re.sub(r"[^\w\sа-яіїєґё]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    return s


async def resolve_channel_entity(client: TelegramClient, channel: str):
    """Підтримує як публічні @username, так і приватні інвайт-посилання https://t.me/+..."""
    invite_match = re.search(r"t\.me/\+([A-Za-z0-9_-]+)", channel)
    if invite_match:
        invite_hash = invite_match.group(1)
        try:
            invite_info = await client(CheckChatInviteRequest(invite_hash))
            if hasattr(invite_info, "chat"):
                return invite_info.chat
        except Exception:
            pass
        try:
            updates = await client(ImportChatInviteRequest(invite_hash))
            if getattr(updates, "chats", None):
                return updates.chats[0]
        except UserAlreadyParticipantError:
            invite_info = await client(CheckChatInviteRequest(invite_hash))
            if hasattr(invite_info, "chat"):
                return invite_info.chat
    return await client.get_entity(channel)


async def fetch_post_comments(client: TelegramClient, entity, channel_label: str, message_id: int) -> list[str]:
    comments = []
    try:
        async for reply in client.iter_messages(entity, reply_to=message_id, limit=25):
            if reply.text:
                clean_reply = reply.text.strip().replace("\n", " ")
                if len(clean_reply) > 3:
                    comments.append(f"- [{channel_label}] {clean_reply}")
        await asyncio.sleep(1.0)
    except Exception as e:
        print(f"Не вдалося зібрати коментарі для поста {message_id} у {channel_label}: {e}")
    return comments


async def collect_data(seen_set: set[str]) -> tuple[list[str], list[str]]:
    cutoff_time = datetime.now(timezone.utc) - timedelta(hours=HOURS_BACK)
    newly_seen_ids: list[str] = []

    unique_posts: list[dict] = []
    skipped_duplicates = 0

    async with TelegramClient(StringSession(SESSION_STRING), API_ID, API_HASH) as client:
        for idx, channel in enumerate(CHANNELS):
            try:
                entity = await resolve_channel_entity(client, channel)
                channel_title = getattr(entity, "title", channel)
                username = getattr(entity, "username", None)
                channel_ref = f"@{username}" if username else channel
                channel_label = f"{channel_title} ({channel_ref})"
                print(f"Сканування [{idx + 1}/{len(CHANNELS)}]: {channel_label}")

                async for message in client.iter_messages(entity, limit=40):
                    if not message.date or message.date < cutoff_time:
                        break

                    if not message.text:
                        continue

                    post_key = f"{channel_ref}:{message.id}"
                    if post_key in seen_set:
                        continue

                    newly_seen_ids.append(post_key)
                    raw_post_text = message.text.strip()
                    norm_text = normalize_for_dedup(raw_post_text)

                    # Перевіряємо, чи вже є +/- такий самий пост за ці ж 3 години
                    matched_idx = None
                    if len(norm_text) >= 25 and norm_text:
                        words_a = set(norm_text.split())
                        for i, item in enumerate(unique_posts):
                            prev_norm = item["norm_text"]
                            if not prev_norm:
                                continue
                            len_ratio = min(len(norm_text), len(prev_norm)) / max(len(norm_text), len(prev_norm))
                            if len_ratio < 0.45:
                                continue
                            words_b = set(prev_norm.split())
                            jaccard = len(words_a & words_b) / max(1, len(words_a | words_b))
                            seq_ratio = SequenceMatcher(None, norm_text[:600], prev_norm[:600]).ratio()
                            if seq_ratio >= SIMILARITY_THRESHOLD or (jaccard >= 0.62 and seq_ratio >= 0.55):
                                matched_idx = i
                                break

                    comments = []
                    if message.replies and message.replies.replies > 0:
                        comments = await fetch_post_comments(client, entity, channel_label, message.id)

                    if matched_idx is not None:
                        skipped_duplicates += 1
                        target_post = unique_posts[matched_idx]
                        if channel_label not in target_post["channels"]:
                            target_post["channels"].append(channel_label)
                        target_post["comments"].extend(comments)
                        print(
                            f"  ↳ Об'єднано пост {message.id} ({channel_label}) з уже знайденим "
                            f"(усього каналів: {len(target_post['channels'])}, додано коментів: {len(comments)})"
                        )
                        continue

                    post_time = message.date.strftime("%Y-%m-%d %H:%M UTC")
                    unique_posts.append({
                        "channels": [channel_label],
                        "post_time": post_time,
                        "raw_text": raw_post_text,
                        "norm_text": norm_text,
                        "comments": comments,
                    })

                await asyncio.sleep(0.8)

            except Exception as e:
                print(f"Помилка доступу до каналу {channel}: {e}")

    collected_blocks: list[str] = []
    for item in unique_posts:
        channels_str = ", ".join(item["channels"])
        lines = [
            f"=== КАНАЛИ ({len(item['channels'])} шт.): {channels_str} | ЧАС: {item['post_time']} ===",
            f"ТЕКСТ ПОСТА (опубліковано в усіх перелічених каналах):\n{item['raw_text']}",
        ]
        if item["comments"]:
            lines.append(
                f"УСІ КОМЕНТАРІ З УСІХ КАНАЛІВ ({len(item['comments'])} шт.):\n" + "\n".join(item["comments"])
            )
        else:
            lines.append("КОМЕНТАРІ: відсутні або закриті.")
        collected_blocks.append("\n".join(lines))

    print(f"Унікальних постів для аналізу: {len(collected_blocks)} | Об'єднано дублів з інших каналів: {skipped_duplicates}")
    return collected_blocks, newly_seen_ids


def build_batches(blocks: list[str], max_chars: int) -> list[str]:
    batches: list[str] = []
    current: list[str] = []
    current_len = 0
    separator = "\n\n" + ("-" * 40) + "\n\n"

    for block in blocks:
        block_len = len(block) + len(separator)
        if current and (current_len + block_len > max_chars):
            batches.append(separator.join(current))
            current = [block]
            current_len = len(block)
        else:
            current.append(block)
            current_len += block_len

    if current:
        batches.append(separator.join(current))

    return batches


def analyze_batch_with_groq(client: Groq, batch_text: str) -> str:
    for attempt in range(3):
        try:
            response = client.chat.completions.create(
                model="openai/gpt-oss-120b",
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"Проаналізуй ці дані з Telegram-каналів Полтавщини:\n\n{batch_text}"},
                ],
                temperature=0.2,
                max_tokens=2800,
            )
            usage = getattr(response, "usage", None)
            if usage:
                print(
                    f"📊 Токени Groq: in={usage.prompt_tokens}, "
                    f"out={usage.completion_tokens}, total={usage.total_tokens}"
                )
            return (response.choices[0].message.content or "").strip()
        except RateLimitError as e:
            print(f"⏳ Словили 429 RateLimitError (спроба {attempt + 1}/3): {e}. Чекаю 65 сек...")
            time.sleep(65)
        except Exception as e:
            print(f"❌ Помилка запиту до Groq (спроба {attempt + 1}/3): {e}")
            time.sleep(10)

    return "NO_SIGNALS"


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

    print(f"1. Збір нових постів та коментарів за останні {HOURS_BACK} год ({len(CHANNELS)} каналів)...")
    collected_blocks, newly_seen_ids = await collect_data(seen_set)

    if newly_seen_ids:
        updated_seen = seen_list + newly_seen_ids
        save_seen_posts(updated_seen)

    if not collected_blocks:
        print(f"Нових унікальних постів за останні {HOURS_BACK} год немає.")
        return

    batches = build_batches(collected_blocks, MAX_CHARS_PER_BATCH)
    batches_to_run = batches[:MAX_GROQ_BATCHES_PER_RUN]
    print(
        f"2. Сформовано батчів: {len(batches)}, до аналізу піде: {len(batches_to_run)} "
        f"(таймбрейк {SLEEP_BETWEEN_GROQ_CALLS} сек між запитами)..."
    )

    groq_client = Groq(api_key=GROQ_API_KEY)
    reports: list[str] = []

    for idx, batch in enumerate(batches_to_run):
        print(f"Аналіз батчу {idx + 1}/{len(batches_to_run)} (символів: {len(batch)})...")
        res = analyze_batch_with_groq(groq_client, batch)

        if res and res != "NO_SIGNALS" and "NO_SIGNALS" not in res[:25]:
            reports.append(res)

        if idx < len(batches_to_run) - 1:
            print(f"⏸ Таймбрейк {SLEEP_BETWEEN_GROQ_CALLS} сек...")
            time.sleep(SLEEP_BETWEEN_GROQ_CALLS)

    if reports:
        final_report = "\n\n---\n\n".join(reports)
        print("3. Відправка звіту в Telegram...")
        send_telegram_alert(final_report)
    else:
        print("3. Критичних сигналів не виявлено (NO_SIGNALS).")


if __name__ == "__main__":
    asyncio.run(main())
