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
    # Полтава (25)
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
GROQ_MODEL = "openai/gpt-oss-120b"
SLEEP_BETWEEN_GROQ_CALLS = 35
MAX_GROQ_BATCHES_PER_RUN = 14
MAX_CHARS_PER_BATCH = 4200
FINAL_REPORT_MAX_CHARS = 5000

# Поріг схожості постів між різними каналами (0.0 .. 1.0)
SIMILARITY_THRESHOLD = 0.72


EXTRACT_SYSTEM_PROMPT = """
Ти — OSINT-екстрактор фактів і сигналів для моніторингу Полтавської області.
Проаналізуй наданий батч повідомлень і коментарів з Telegram-каналів.

ТВОЄ ЗАВДАННЯ:
Витягти ЛИШЕ реальні, суспільно значущі негативні, кризові або конфліктні події,
пов'язані з Полтавською областю (міста, громади, вулиці, дороги, інфраструктура,
влада, суспільні настрої).

НЕ ВКЛЮЧАЙ:
- звичайні графіки відключень світла (ГПВ/ГАВ) без аварій і масового невдоволення;
- планові комунальні відключення/ремонти без скарг, аварій чи конфліктів;
- одиничні ДТП, поодинокі штрафи/вироки, поодинокі підозри на хвороби без спалаху;
- рекламу, розіграші, оголошення, побутовий спам, загальноукраїнські новини без локальної прив'язки;
- слабкі або сумнівні інциденти (критичність нижче СЕРЕДНІЙ).

ПРАВИЛА ДОСТОВІРНОСТІ:
- Використовуй ТІЛЬКИ факти, цифри, дати, канали (@username) і дослівні цитати з тексту.
- Не вигадуй нічого. Звинувачення користувачів у корупції/зловживаннях позначай як звинувачення користувачів.
- Якщо згадується подія/рішення з іншої дати — вкажи цю дату в event_date.

ПОВЕРНИ СТРОГО ВАЛІДНИЙ JSON-ОБ'ЄКТ ТАКОГО ВИГЛЯДУ (без тексту до чи після JSON):
{
  "events": [
    {
      "topic_key": "короткий ключ теми і локації, напр. оренда_квартир_полтава",
      "title": "коротка суть події українською",
      "category": "суспільно-політичний негатив | соціальна напруга | критична інфраструктура | громадська безпека",
      "criticality": "ВИСОКИЙ | СЕРЕДНІЙ",
      "confidence": "ВИСОКИЙ | СЕРЕДНІЙ | НИЗЬКИЙ",
      "location": "населений пункт / район / вулиця / об'єкт або не встановлено",
      "event_date": "дата події/рішення з тексту або не вказано",
      "sources": ["@username (постів: X, коментарів: Y)"],
      "facts": "коротко підтверджені факти, цифри, причини",
      "comments_quotes": ["дослівна цитата з коментаря"],
      "mood_and_risk": "коротко настрої в коментарях, причина напруги та ризик"
    }
  ]
}

Якщо значущих подій у батчі немає, поверни: {"events": []}
"""

FINAL_REPORT_SYSTEM_PROMPT = """
Ти — професійний OSINT-аналітик системи моніторингу ситуації в Полтавській області.
На вхід ти отримуєш уже об'єднаний та очищений від дублів список подій (у JSON).

ТВОЄ ЗАВДАННЯ:
Сформувати єдиний, структурований, лаконічний OSINT-звіт без вступів і зайвих слів.
Розташуй сигнали від ВИСОКОЇ критичності до СЕРЕДНЬОЇ.
Не вигадуй фактів — спирайся лише на передані дані.
Прямі цитати наводь лише ті, що є у вхідних даних.

ФОРМАТ КОЖНОГО СИГНАЛУ:
🚨 OSINT-СИГНАЛ №[номер]: Полтавська область — [коротка суть] ([дата])
- Категорія: [категорія] | Критичність: [ВИСОКИЙ/СЕРЕДНІЙ] | Достовірність: [ВИСОКИЙ/СЕРЕДНІЙ/НИЗЬКИЙ] | Масштаб: [ОДИНИЧНИЙ/ЛОКАЛЬНИЙ/МАСОВИЙ]
- Локація: [локація]
- Джерела: [об'єднані канали та лічильники постів/коментарів]
- Суть та настрої: [коротко суть, настрої, ключові претензії + 1–2 точні цитати, якщо є]
- Причина напруги та ризик: [коротко причина напруги та можливий розвиток]

Між сигналами став розділювач:
---

Якщо подій немає або всі неактуальні — поверни РІВНО: NO_SIGNALS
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


def call_groq_chat(
    client: Groq,
    system_prompt: str,
    user_content: str,
    max_tokens: int = 1800,
    json_mode: bool = False,
) -> str:
    for attempt in range(3):
        try:
            kwargs = {
                "model": GROQ_MODEL,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.2,
                "max_tokens": max_tokens,
            }
            if json_mode:
                kwargs["response_format"] = {"type": "json_object"}

            response = client.chat.completions.create(**kwargs)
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

    return '{"events": []}' if json_mode else "NO_SIGNALS"


def _parse_json_events(raw_text: str) -> list[dict]:
    """Етап 1 (парсинг): дістає валідний список events із відповіді екстрактора."""
    if not raw_text:
        return []
    cleaned = raw_text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if not match:
            return []
        try:
            data = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []

    events = data.get("events", []) if isinstance(data, dict) else []
    valid: list[dict] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        crit = str(ev.get("criticality", "")).upper().strip()
        if crit not in {"ВИСОКИЙ", "СЕРЕДНІЙ"}:
            continue
        if not str(ev.get("title", "")).strip() and not str(ev.get("facts", "")).strip():
            continue
        ev["criticality"] = crit
        valid.append(ev)
    return valid


def _norm_compare_str(ev: dict) -> str:
    base = f"{ev.get('topic_key', '')} {ev.get('title', '')} {ev.get('location', '')}"
    base = re.sub(r"[^a-zа-яіїєґ0-9_]+", " ", base.lower())
    return re.sub(r"\s+", " ", base).strip()


def _extract_handles_from_event(ev: dict) -> set[str]:
    joined = " ".join(ev.get("sources") or []) + " " + str(ev.get("facts", ""))
    return {h.lower() for h in re.findall(r"@\w+", joined)}


def _is_same_event_json(a: dict, b: dict) -> bool:
    key_a = str(a.get("topic_key", "")).strip().lower()
    key_b = str(b.get("topic_key", "")).strip().lower()
    if key_a and key_b and key_a == key_b:
        return True

    sim = SequenceMatcher(None, _norm_compare_str(a), _norm_compare_str(b)).ratio()
    if sim >= 0.62:
        return True

    shared_handles = bool(_extract_handles_from_event(a) & _extract_handles_from_event(b))
    if shared_handles and sim >= 0.42:
        return True

    return False


def _merge_two_events(base: dict, inc: dict) -> dict:
    """Об'єднує дві події з різних батчів без втрати деталей, джерел і цитат."""
    merged = dict(base)

    if len(str(inc.get("title", ""))) > len(str(base.get("title", ""))):
        merged["title"] = inc["title"]

    if len(str(inc.get("facts", ""))) > len(str(base.get("facts", ""))):
        merged["facts"] = inc["facts"]
    elif inc.get("facts") and str(inc["facts"]) not in str(base.get("facts", "")):
        merged["facts"] = f"{base.get('facts', '')} {inc['facts']}".strip()

    if len(str(inc.get("mood_and_risk", ""))) > len(str(base.get("mood_and_risk", ""))):
        merged["mood_and_risk"] = inc["mood_and_risk"]
    elif inc.get("mood_and_risk") and str(inc["mood_and_risk"]) not in str(base.get("mood_and_risk", "")):
        merged["mood_and_risk"] = f"{base.get('mood_and_risk', '')} {inc['mood_and_risk']}".strip()

    loc_b = str(base.get("location", ""))
    loc_i = str(inc.get("location", ""))
    if loc_i and loc_i != "не встановлено" and loc_i not in loc_b:
        merged["location"] = loc_i if loc_b in {"", "не встановлено"} else f"{loc_b}; {loc_i}"

    if not base.get("event_date") or base.get("event_date") == "не вказано":
        if inc.get("event_date"):
            merged["event_date"] = inc["event_date"]

    if inc.get("criticality") == "ВИСОКИЙ":
        merged["criticality"] = "ВИСОКИЙ"

    srcs = list(base.get("sources") or [])
    for s in (inc.get("sources") or []):
        if s and s not in srcs:
            srcs.append(s)
    merged["sources"] = srcs

    quotes = list(base.get("comments_quotes") or [])
    for q in (inc.get("comments_quotes") or []):
        if q and q not in quotes and len(quotes) < 4:
            quotes.append(q)
    merged["comments_quotes"] = quotes

    return merged


def merge_events_globally(raw_events: list[dict]) -> list[dict]:
    """Етап 2: глобальне об'єднання однакових подій між батчами та пріоритизація."""
    merged_list: list[dict] = []

    for ev in raw_events:
        matched_idx = None
        for idx, existing in enumerate(merged_list):
            if _is_same_event_json(existing, ev):
                matched_idx = idx
                break
        if matched_idx is not None:
            merged_list[matched_idx] = _merge_two_events(merged_list[matched_idx], ev)
        else:
            merged_list.append(dict(ev))

    rank = {"ВИСОКИЙ": 0, "СЕРЕДНІЙ": 1}
    merged_list.sort(key=lambda x: rank.get(x.get("criticality", "СЕРЕДНІЙ"), 2))
    return merged_list


def _renumber_signals(report_text: str, start_num: int = 1) -> tuple[str, int]:
    """Перенумеровує блоки OSINT-СИГНАЛ поспіль і повертає (текст, наступний_номер)."""
    blocks = [b.strip() for b in re.split(r"\n\s*---\s*\n", report_text.strip()) if b.strip()]
    out_blocks = []
    num = start_num
    for blk in blocks:
        if "OSINT-СИГНАЛ" in blk:
            blk = re.sub(
                r"^(🚨\s*OSINT-СИГНАЛ\s*)№?\d*\s*:",
                rf"\1№{num}:",
                blk,
                count=1,
            )
            num += 1
        out_blocks.append(blk)
    return "\n\n---\n\n".join(out_blocks), num


def build_final_osint_report(client: Groq, grouped_events: list[dict]) -> str:
    """Етап 3: формує єдиний структурований OSINT-звіт зі згрупованих подій."""
    if not grouped_events:
        return "NO_SIGNALS"

    chunks: list[list[dict]] = []
    current_chunk: list[dict] = []
    current_len = 0

    for ev in grouped_events:
        ev
