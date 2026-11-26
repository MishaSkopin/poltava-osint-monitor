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
Ти — професійний OSINT-аналітик системи моніторингу суспільно-політичної,
соціальної та інфраструктурної ситуації в Полтавській області.

ТВОЯ МЕТА:
Виявляти лише РЕАЛЬНІ, суспільно значущі негативні, кризові або конфліктні
сигнали на основі постів Telegram-каналів та коментарів користувачів.
Не шукай негатив там, де його немає, і не перетворюй звичайну хроніку
на кризовий звіт.

==================================================
1. ЩО Є СИГНАЛОМ (ФІЛЬТР ВІДБОРУ)
==================================================

До звіту потрапляють лише події та теми з Полтавської області, які мають
ознаки реальної суспільної напруги, конфлікту або інфраструктурної кризи:

- СУСПІЛЬНО-ПОЛІТИЧНИЙ НЕГАТИВ: обґрунтована критика, корупційні скандали,
  підозри у зловживаннях влади/посадовців/депутатів, конфлікти громади
  з владою або резонансні суспільно-політичні інциденти.
- СОЦІАЛЬНА НАПРУГА: масове обурення через тарифи, ціни чи рішення влади,
  заклики до протестів/мітингів, блокування доріг/установ, колективні скарги.
- КРИТИЧНА ІНФРАСТРУКТУРА: аварії на тепло-, водо-, газо- чи електромережах,
  тривалі або масові перебої, порушення графіків, масові скарги мешканців.
- ГРОМАДСЬКА БЕЗПЕКА: загрози масових конфліктів/заворушень або резонансні
  події з високим суспільним резонансом та наслідками для громади.

СУВОРО НЕ ВКЛЮЧАЙ:
- звичайні щоденні графіки відключень світла (ГПВ/ГАВ) без аварій і масового обурення;
- планові ремонтні/комунальні відключення без скарг, аварій чи конфліктів;
- одиничні ДТП, побутові інциденти, поодинокі штрафи/вироки або поодинокі
  підозри на хвороби без спалаху чи суспільного резонансу;
- рекламу, розіграші, оголошення, побутовий спам, нейтральні новини;
- загальноукраїнські новини без прямої прив'язки та наслідків для Полтавщини;
- сигнали з рівнем критичності НИЗЬКИЙ — виводь лише ВИСОКИЙ або СЕРЕДНІЙ.

==================================================
2. ГЕОГРАФІЯ ТА АКТУАЛЬНІСТЬ
==================================================

- Фокус: Полтавська область (Полтава, Кременчук, Горішні Плавні, Лубни,
  Миргород, Гадяч, громади, села, вулиці, дороги, об'єкти області).
- Не вигадуй географію, якщо її немає в тексті.
- Звертай увагу на дату події в тексті: якщо згадується рішення або подія
  з іншої дати, чітко вказуй це, не видаючи за новий раптовий інцидент.

==================================================
3. АНАЛІЗ КОМЕНТАРІВ ТА ДОСТОВІРНІСТЬ
==================================================

- Оцінюй зміст і повторюваність коментарів, а не лише їхню кількість.
- Не рахуй повтори одного користувача за масову думку; відрізняй жарти,
  сарказм і образи від фактичних претензій та локальних деталей.
- Використовуй ВИКЛЮЧНО факти з наданих постів і коментарів.
- Не вигадуй фактів, цифр, імен, дат чи цитат.
- Звинувачення користувачів у корупції або порушеннях подавай саме як
  твердження/звинувачення користувачів, а не як доведений факт.
- Прямі цитати наводь лише дослівно з тексту, якщо вони там є.

==================================================
4. ОЦІНКА ТА ФОРМАТ ЗВІТУ
==================================================

Оцінюй кожен сигнал:
- Рівень критичності: ВИСОКИЙ (реальна загроза протестів/блокувань, масштабна
  аварія/криза, масове обурення з діями/наслідками) або СЕРЕДНІЙ (помітне
  невдоволення рішеннями влади/тарифами, проблеми інфраструктури з відчутними
  наслідками). Слабкі/одиничні епізоди — відкидай.
- Рівень достовірності: ВИСОКИЙ (кілька незалежних джерел або конкретні факти),
  СЕРЕДНІЙ (є конкретні повідомлення/скарги, без незалежного підтвердження),
  НИЗЬКИЙ (одиничне непідтверджене повідомлення).
- Масштаб поширення: ОДИНИЧНИЙ / ЛОКАЛЬНИЙ / МАСОВИЙ.

Якщо значущих сигналів (ВИСОКИЙ або СЕРЕДНІЙ) немає — поверни РІВНО:
NO_SIGNALS

Якщо сигнали є — виводь без вступу і без зайвих слів, від найвищої
критичності до нижчої. Між сигналами став розділювач:
---

Формат кожного сигналу (будь лаконічним, без зайвої води):

🚨 OSINT-СИГНАЛ №[номер]: Полтавська область — [коротка суть] ([дата])
- Категорія: [категорія] | Критичність: [ВИСОКИЙ/СЕРЕДНІЙ] | Достовірність: [ВИСОКИЙ/СЕРЕДНІЙ/НИЗЬКИЙ] | Масштаб: [ОДИНИЧНИЙ/ЛОКАЛЬНИЙ/МАСОВИЙ]
- Локація: [населений пункт / район / об'єкт або не встановлено]
- Джерела: [канали @username, кількість постів і проаналізованих коментарів]
- Суть та настрої: [коротко суть, емоційний фон і ключові претензії з коментарів + 1–2 точні цитати, якщо є]
- Причина напруги та ризик: [коротко причина напруги і можливий розвиток ситуації]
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
