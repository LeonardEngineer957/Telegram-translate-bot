import asyncio
import html
import io
import logging
import os
import shutil
import ssl
import tempfile
import time
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import asyncpg
import edge_tts
from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)
from groq import AsyncGroq

# ================= LOGGING =================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("leotercumebot")

# ================= AYARLAR =================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
GROQ_API_KEY = (os.getenv("GROQ_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

WHISPER_MODEL = "whisper-large-v3-turbo"
TRANSLATE_MODEL = "openai/gpt-oss-120b"
FALLBACK_MODEL = "openai/gpt-oss-20b"

MAX_TEXT_LEN = 1500
FREE_VOICE_LIMIT = 5

VIP_WEEK_PRICE_STARS = 30
VIP_WEEK_DAYS = 7
VIP_MONTH_PRICE_STARS = 100
VIP_MONTH_DAYS = 30

MAX_FREE_VOICE_SEC = 60
MAX_VIP_VOICE_SEC = 300

# Dillər: (kod, bayraq + ad, AI üçün tam ad, edge-tts səs kodu)
LANGUAGES_PAGE_1 = [
    ("az", "🇦🇿 Azərbaycanca", "Azerbaijani", "az-AZ-BabekNeural"),
    ("tr", "🇹🇷 Türkçe", "Turkish", "tr-TR-AhmetNeural"),
    ("ru", "🇷🇺 Русский", "Russian", "ru-RU-DmitryNeural"),
    ("en", "🇬🇧 English", "English", "en-GB-RyanNeural"),
    ("hi", "🇮🇳 हिन्दी", "Hindi", "hi-IN-MadhurNeural"),
    ("id", "🇮🇩 Indonesia", "Indonesian", "id-ID-ArdiNeural"),
    ("pt", "🇧🇷 Português", "Portuguese (Brazil)", "pt-BR-AntonioNeural"),
    ("es", "🇪🇸 Español", "Spanish", "es-ES-AlvaroNeural"),
    ("ar", "🇸🇦 العربية", "Arabic", "ar-SA-HamedNeural"),
    ("de", "🇩🇪 Deutsch", "German", "de-DE-ConradNeural"),
    ("pcm", "🇳🇬 Pidgin (NG)", "Nigerian Pidgin", "en-NG-AbeoNeural"),
    ("uz", "🇺🇿 O'zbekcha", "Uzbek", "uz-UZ-SardorNeural"),
]

LANGUAGES_PAGE_2 = [
    ("uk", "🇺🇦 Українська", "Ukrainian", "uk-UA-OstapNeural"),
    ("vi", "🇻🇳 Tiếng Việt", "Vietnamese", "vi-VN-NamMinhNeural"),
    ("fr", "🇫🇷 Français", "French", "fr-FR-HenriNeural"),
    ("it", "🇮🇹 Italiano", "Italian", "it-IT-DiegoNeural"),
    ("fa", "🇮🇷 فارسی", "Persian", "fa-IR-FaridNeural"),
    ("yo", "🇳🇬 Yorùbá", "Yoruba", "en-NG-AbeoNeural"),
    ("ha", "🇳🇬 Hausa", "Hausa", "en-NG-AbeoNeural"),
    ("zh", "🇨🇳 中文", "Chinese (Simplified)", "zh-CN-YunxiNeural"),
    ("ko", "🇰🇷 한국어", "Korean", "ko-KR-InJoonNeural"),
    ("ja", "🇯🇵 日本語", "Japanese", "ja-JP-KeitaNeural"),
]

ALL_LANGS = {item[0]: item for item in (LANGUAGES_PAGE_1 + LANGUAGES_PAGE_2)}

QUICK_CMD_MAP = {
    "az": "az",
    "tr": "tr",
    "ru": "ru",
    "en": "en",
    "ng": "pcm",
    "hi": "hi",
    "id": "id",
    "pt": "pt",
    "es": "es",
    "ar": "ar",
    "de": "de",
    "uz": "uz",
}

# ================= NEON POSTGRESQL BAZASI =================
db_pool: Optional[asyncpg.Pool] = None

def clean_pg_dsn(url: str) -> str:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    query.pop("sslmode", None)
    query.pop("channel_binding", None)
    new_query = urlencode(query, doseq=True)
    return urlunparse(parsed._replace(query=new_query))

async def init_db():
    global db_pool
    dsn = clean_pg_dsn(DATABASE_URL)
    ssl_ctx = ssl.create_default_context()
    db_pool = await asyncpg.create_pool(
        dsn=dsn,
        ssl=ssl_ctx,
        min_size=1,
        max_size=5,
        command_timeout=30,
    )

    async with db_pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS translator_users (
                user_id BIGINT PRIMARY KEY,
                lang_code TEXT DEFAULT 'az',
                voice_enabled BOOLEAN DEFAULT TRUE,
                free_voice_used INTEGER DEFAULT 0,
                vip_until BIGINT DEFAULT 0
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS translator_tts_cache (
                id SERIAL PRIMARY KEY,
                text TEXT NOT NULL,
                lang_code TEXT NOT NULL,
                created_at BIGINT NOT NULL
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS translator_payments (
                id SERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL,
                charge_id TEXT,
                amount INTEGER NOT NULL,
                created_at BIGINT NOT NULL
            )
        """)
    logger.info("Neon PostgreSQL bazasına qoşuldu.")

async def get_user(user_id: int) -> dict:
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT user_id, lang_code, voice_enabled, free_voice_used, vip_until FROM translator_users WHERE user_id = $1",
            user_id,
        )
        if row:
            return dict(row)
        await conn.execute(
            "INSERT INTO translator_users (user_id) VALUES ($1) ON CONFLICT (user_id) DO NOTHING",
            user_id,
        )
        row = await conn.fetchrow(
            "SELECT user_id, lang_code, voice_enabled, free_voice_used, vip_until FROM translator_users WHERE user_id = $1",
            user_id,
        )
        return dict(row)

async def set_user_lang(user_id: int, lang_code: str):
    await get_user(user_id)
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE translator_users SET lang_code = $1 WHERE user_id = $2",
            lang_code, user_id,
        )

async def toggle_user_voice(user_id: int) -> bool:
    u = await get_user(user_id)
    new_val = not u["voice_enabled"]
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE translator_users SET voice_enabled = $1 WHERE user_id = $2",
            new_val, user_id,
        )
    return new_val

async def increment_voice_used(user_id: int):
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE translator_users SET free_voice_used = free_voice_used + 1 WHERE user_id = $1",
            user_id,
        )

async def activate_vip(user_id: int, charge_id: str, amount: int, days: int):
    u = await get_user(user_id)
    now = int(time.time())
    base = max(now, u["vip_until"])
    new_vip = base + days * 86400
    async with db_pool.acquire() as conn:
        await conn.execute(
            "UPDATE translator_users SET vip_until = $1 WHERE user_id = $2",
            new_vip, user_id,
        )
        await conn.execute(
            "INSERT INTO translator_payments (user_id, charge_id, amount, created_at) VALUES ($1, $2, $3, $4)",
            user_id, charge_id, amount, now,
        )

def is_vip(user: dict) -> bool:
    return user["vip_until"] > int(time.time())

def vip_days_left(user: dict) -> int:
    diff = user["vip_until"] - int(time.time())
    if diff <= 0:
        return 0
    return max(1, (diff + 86399) // 86400)

async def save_tts_cache(text: str, lang_code: str) -> int:
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "INSERT INTO translator_tts_cache (text, lang_code, created_at) VALUES ($1, $2, $3) RETURNING id",
            text[:MAX_TEXT_LEN], lang_code, int(time.time()),
        )
        return row["id"]

async def get_tts_cache(cache_id: int) -> Optional[tuple[str, str]]:
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT text, lang_code FROM translator_tts_cache WHERE id = $1",
            cache_id,
        )
        if not row:
            return None
        return row["text"], row["lang_code"]

# ================= KLAVİATURALAR =================
def build_vip_buttons() -> list[list[InlineKeyboardButton]]:
    return [
        [InlineKeyboardButton(text=f"⭐ Həftəlik VIP — 7 gün ({VIP_WEEK_PRICE_STARS} ⭐️)", callback_data="buy_vip:7")],
        [InlineKeyboardButton(text=f"💎 Aylıq VIP — 30 gün ({VIP_MONTH_PRICE_STARS} ⭐️)", callback_data="buy_vip:30")],
    ]

def build_start_keyboard(user: dict, page: int = 1) -> InlineKeyboardMarkup:
    langs = LANGUAGES_PAGE_1 if page == 1 else LANGUAGES_PAGE_2
    rows = []
    for i in range(0, len(langs), 2):
        pair = langs[i : i + 2]
        row = []
        for code, label, _, _ in pair:
            mark = " ✅" if user["lang_code"] == code else ""
            row.append(InlineKeyboardButton(text=f"{label}{mark}", callback_data=f"lang:{code}:{page}"))
        rows.append(row)

    if page == 1:
        rows.append([InlineKeyboardButton(text="➕ Digər dillər ➡️", callback_data="page:2")])
    else:
        rows.append([InlineKeyboardButton(text="⬅️ Əsas dillər", callback_data="page:1")])

    voice_status = "Açıq ✅" if user["voice_enabled"] else "Bağlı ❌"
    rows.append([InlineKeyboardButton(text=f"🔊 Səsli cavab (Voice): {voice_status}", callback_data=f"toggle_voice:{page}")])

    if is_vip(user):
        days_left = vip_days_left(user)
        rows.append([InlineKeyboardButton(text=f"⭐ VIP aktivdir ({days_left} gün) — Uzat ➕", callback_data="vip_plans")])
    else:
        rows.extend(build_vip_buttons())

    return InlineKeyboardMarkup(inline_keyboard=rows)

def build_result_keyboard(cache_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🔊 Səsləndir (Voice)", callback_data=f"tts:{cache_id}"),
            InlineKeyboardButton(text="🌐 Dili dəyiş", callback_data="open_settings"),
        ]
    ])

# ================= GROQ AI & SƏS MÜHƏRRİKİ =================
groq_client = AsyncGroq(api_key=GROQ_API_KEY)

def get_ffmpeg_path() -> Optional[str]:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None

async def translate_text_groq(text: str, target_lang_name: str) -> str:
    sys_prompt = (
        f"You are a native, fluent translator into {target_lang_name}. "
        f"Translate the user's message naturally and idiomatically into {target_lang_name} — "
        f"NEVER translate word-for-word when a natural spoken phrasing exists. "
        f"Preserve slang, emotion, tone, and real meaning accurately (fixing obvious speech-to-text typos from context). "
        f"Output ONLY the final translated text without quotes, notes, or explanations."
    )
    for model_id in (TRANSLATE_MODEL, FALLBACK_MODEL):
        try:
            resp = await groq_client.chat.completions.create(
                model=model_id,
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": text},
                ],
                temperature=0.2,
            )
            result = (resp.choices[0].message.content or "").strip()
            if result:
                return result
        except Exception as e:
            logger.warning(f"Model {model_id} xətası: {e}")
            if model_id == FALLBACK_MODEL:
                raise
    return ""

async def transcribe_audio_groq(audio_bytes: bytes, filename: str, mime_type: str) -> str:
    resp = await groq_client.audio.transcriptions.create(
        file=(filename, audio_bytes, mime_type),
        model=WHISPER_MODEL,
    )
    return (resp.text or "").strip()

async def generate_tts_file(text: str, lang_code: str) -> tuple[str, bool]:
    voice_name = ALL_LANGS.get(lang_code, ALL_LANGS["en"])[3]
    tmp_dir = tempfile.mkdtemp()
    mp3_path = os.path.join(tmp_dir, "tts.mp3")
    ogg_path = os.path.join(tmp_dir, "tts.ogg")

    communicate = edge_tts.Communicate(text[:MAX_TEXT_LEN], voice_name)
    await communicate.save(mp3_path)

    ffmpeg_exe = get_ffmpeg_path()
    if ffmpeg_exe:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg_exe, "-y", "-i", mp3_path, "-c:a", "libopus", "-b:a", "48k", ogg_path,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
        if proc.returncode == 0 and os.path.exists(ogg_path):
            os.remove(mp3_path)
            return ogg_path, True

    return mp3_path, False

# ================= ORTAQ TƏRCÜMƏ FUNKSİYASI =================
async def process_translation(message: Message, target_msg: Message, bot: Bot, user: dict, lang_code: str):
    lang_info = ALL_LANGS.get(lang_code, ALL_LANGS["az"])
    _, lang_label, lang_en_name, _ = lang_info
    flag_only = lang_label.split(" ")[0]
    is_group = message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)

    media_obj = target_msg.voice or target_msg.video_note or target_msg.audio
    if media_obj:
        duration = getattr(media_obj, "duration", 0) or 0
        if duration < 1:
            await message.reply("⚠️ Səs çox qısadır və ya boşdur.")
            return

        vip = is_vip(user)
        max_sec = MAX_VIP_VOICE_SEC if vip else MAX_FREE_VOICE_SEC
        if duration > max_sec:
            await message.reply(f"⚠️ Səs limiti aşıldı (Maksimum: {max_sec} saniyə).")
            return

        if not vip and user["free_voice_used"] >= FREE_VOICE_LIMIT:
            kb = InlineKeyboardMarkup(inline_keyboard=build_vip_buttons())
            await message.reply(
                "🔒 Pulsuz səsli tərcümə limitiniz (5/5) bitdi.\n"
                "Limitsiz davam etmək üçün aşağıdan VIP paketi seçin:",
                reply_markup=kb,
            )
            return

        wait_msg = await message.reply("🎙 <i>Dinlənilir və tərcümə olunur...</i>")
        try:
            buf = io.BytesIO()
            await bot.download(media_obj.file_id, destination=buf)
            audio_bytes = buf.getvalue()

            if target_msg.video_note:
                filename, mime = "video.mp4", "video/mp4"
            elif target_msg.audio:
                filename = target_msg.audio.file_name or "audio.mp3"
                mime = target_msg.audio.mime_type or "audio/mpeg"
            else:
                filename, mime = "voice.ogg", "audio/ogg"

            transcript = await transcribe_audio_groq(audio_bytes, filename, mime)
            if not transcript or len(transcript) < 2:
                await wait_msg.edit_text("⚠️ Səs aydın eşidilmədi, zəhmət olmasa yenidən cəhd edin.")
                return

            translated = await translate_text_groq(transcript[:MAX_TEXT_LEN], lang_en_name)
            if not vip:
                await increment_voice_used(user["user_id"])

            cache_id = await save_tts_cache(translated, lang_info[0])
            await wait_msg.edit_text(
                f"{flag_only} <b>Tərcümə:</b>\n{html.escape(translated)}",
                reply_markup=build_result_keyboard(cache_id),
            )

            if user["voice_enabled"]:
                file_path = None
                try:
                    file_path, is_ogg = await generate_tts_file(translated, lang_info[0])
                    if is_ogg:
                        await wait_msg.reply_voice(FSInputFile(file_path))
                    else:
                        await wait_msg.reply_audio(FSInputFile(file_path), title="Translation")
                except Exception as tts_err:
                    logger.error(f"Avtomatik TTS xətası: {tts_err}")
                finally:
                    if file_path and os.path.exists(file_path):
                        shutil.rmtree(os.path.dirname(file_path), ignore_errors=True)
        except Exception as e:
            logger.exception("Səs tərcüməsi xətası")
            await wait_msg.edit_text(f"⚠️ Xəta baş verdi: {html.escape(str(e)[:120])}")
        return

    source_text = (target_msg.text or target_msg.caption or "").strip()
    if not source_text:
        if not is_group:
            await message.reply("Zəhmət olmasa tərcümə üçün mətn və ya səsli mesaj göndərin.")
        return

    if len(source_text) > MAX_TEXT_LEN:
        await message.reply(f"⚠️ Mətn çox uzundur (Maksimum {MAX_TEXT_LEN} simvol). Zəhmət olmasa hissə-hissə göndərin.")
        return

    wait_msg = await message.reply("⏳ <i>Tərcümə olunur...</i>")
    try:
        translated = await translate_text_groq(source_text, lang_en_name)
        cache_id = await save_tts_cache(translated, lang_info[0])
        await wait_msg.edit_text(
            f"{flag_only} <b>Tərcümə:</b>\n{html.escape(translated)}",
            reply_markup=build_result_keyboard(cache_id),
        )
    except Exception as e:
        logger.exception("Mətn tərcüməsi xətası")
        await wait_msg.edit_text(f"⚠️ Xəta baş verdi: {html.escape(str(e)[:120])}")

# ================= BOT HANDLERLƏRİ =================
router = Router()
BOT_USERNAME = ""

def start_text(user: dict) -> str:
    lang_label = ALL_LANGS.get(user["lang_code"], ALL_LANGS["az"])[1]
    remaining = f"Limitsiz (VIP — {vip_days_left(user)} gün)" if is_vip(user) else f"{max(0, FREE_VOICE_LIMIT - user['free_voice_used'])}/{FREE_VOICE_LIMIT}"
    return (
        "🌍 <b>Tərcüməçi Botuna xoş gəlmisiniz!</b>\n\n"
        f"🎯 Hazırkı diliniz: <b>{lang_label}</b>\n"
        f"🎙 Pulsuz səs tərcüməsi: <b>{remaining}</b>\n\n"
        "📌 <b>Necə istifadə etməli?</b>\n"
        "• <b>Qrupda:</b> İstənilən mesaja/səsə <b>Cavabla (Reply)</b> edib menyudan <code>/az</code>, <code>/tr</code>, <code>/ru</code>, <code>/en</code>, <code>/ng</code> seçin (və ya <code>@"
        f"{BOT_USERNAME}</code> yazın).\n"
        "• <b>Şəxsi çatda:</b> Mətn və ya səsli mesaj göndərin — dərhal seçilmiş dilinizə çevriləcək!\n\n"
        "Aşağıdan əsas dilinizi və <b>Voice</b> ayarını seçin:"
    )

@router.message(CommandStart())
async def cmd_start(message: Message):
    user = await get_user(message.from_user.id)
    await message.answer(start_text(user), reply_markup=build_start_keyboard(user, page=1))

@router.message(Command("paysupport"))
async def cmd_paysupport(message: Message):
    await message.answer("💳 Ödənişlə bağlı suallarınız üçün adminlə əlaqə saxlayın.")

@router.message(Command(*QUICK_CMD_MAP.keys()))
async def cmd_quick_translate(message: Message, bot: Bot):
    if not message.from_user:
        return
    raw_cmd = (message.text or "").split()[0].lstrip("/").split("@")[0].lower()
    lang_code = QUICK_CMD_MAP.get(raw_cmd, "az")
    user = await get_user(message.from_user.id)

    if message.reply_to_message:
        await process_translation(message, message.reply_to_message, bot, user, lang_code)
        return

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1 and parts[1].strip():
        inline_text = parts[1].strip()
        if len(inline_text) > MAX_TEXT_LEN:
            await message.reply(f"⚠️ Mətn çox uzundur (Maksimum {MAX_TEXT_LEN} simvol).")
            return
        _, lang_label, lang_en_name, _ = ALL_LANGS[lang_code]
        wait_msg = await message.reply("⏳ <i>Tərcümə olunur...</i>")
        try:
            translated = await translate_text_groq(inline_text, lang_en_name)
            cache_id = await save_tts_cache(translated, lang_code)
            flag_only = lang_label.split(" ")[0]
            await wait_msg.edit_text(
                f"{flag_only} <b>Tərcümə:</b>\n{html.escape(translated)}",
                reply_markup=build_result_keyboard(cache_id),
            )
        except Exception as e:
            logger.exception("Sürətli komanda xətası")
            await wait_msg.edit_text(f"⚠️ Xəta baş verdi: {html.escape(str(e)[:120])}")
        return

    await set_user_lang(message.from_user.id, lang_code)
    lang_label = ALL_LANGS[lang_code][1]
    await message.reply(
        f"✅ Dil <b>{lang_label}</b> olaraq seçildi!\n"
        f"İndi tərcümə etmək üçün mesaj/səs göndərin və ya qrupda mesaja yanıt verib <code>/{raw_cmd}</code> basın."
    )

@router.callback_query(F.data.startswith("page:"))
async def cb_page(query: CallbackQuery):
    try:
        page = int(query.data.split(":")[1])
    except (IndexError, ValueError):
        await query.answer()
        return
    user = await get_user(query.from_user.id)
    try:
        await query.message.edit_reply_markup(reply_markup=build_start_keyboard(user, page=page))
    except TelegramBadRequest:
        pass
    await query.answer()

@router.callback_query(F.data.startswith("lang:"))
async def cb_set_lang(query: CallbackQuery):
    parts = query.data.split(":")
    if len(parts) < 3:
        await query.answer()
        return
    code, page_str = parts[1], parts[2]
    if code not in ALL_LANGS:
        await query.answer("⚠️ Bu dil köhnəlib, /start ilə yeniləyin.", show_alert=True)
        return
    try:
        page = int(page_str)
    except ValueError:
        page = 1

    await set_user_lang(query.from_user.id, code)
    user = await get_user(query.from_user.id)
    try:
        await query.message.edit_text(start_text(user), reply_markup=build_start_keyboard(user, page=page))
    except TelegramBadRequest:
        pass
    await query.answer(f"✅ Dil seçildi: {ALL_LANGS[code][1]}. İndi mətn və ya səs atın!")

@router.callback_query(F.data.startswith("toggle_voice:"))
async def cb_toggle_voice(query: CallbackQuery):
    try:
        page = int(query.data.split(":")[1])
    except (IndexError, ValueError):
        page = 1
    enabled = await toggle_user_voice(query.from_user.id)
    user = await get_user(query.from_user.id)
    try:
        await query.message.edit_reply_markup(reply_markup=build_start_keyboard(user, page=page))
    except TelegramBadRequest:
        pass
    await query.answer("Səsli cavab açıldı 🔊" if enabled else "Səsli cavab bağlandı 🔇")

@router.callback_query(F.data == "open_settings")
async def cb_open_settings(query: CallbackQuery):
    user = await get_user(query.from_user.id)
    if query.message.chat.type == ChatType.PRIVATE:
        await query.message.answer(start_text(user), reply_markup=build_start_keyboard(user, page=1))
        await query.answer()
    else:
        await query.answer(f"Dili dəyişmək üçün @{BOT_USERNAME} çatında /start yazın!", show_alert=True)

@router.callback_query(F.data == "vip_plans")
async def cb_vip_plans(query: CallbackQuery):
    kb = InlineKeyboardMarkup(inline_keyboard=build_vip_buttons())
    await query.message.answer("⭐ VIP müddətini uzatmaq üçün paket seçin:", reply_markup=kb)
    await query.answer()

@router.callback_query(F.data.startswith("buy_vip:"))
async def cb_buy_vip(query: CallbackQuery):
    plan = query.data.split(":")[1]
    if plan == "7":
        days, price = VIP_WEEK_DAYS, VIP_WEEK_PRICE_STARS
        title = "Həftəlik VIP (7 Gün)"
    else:
        days, price = VIP_MONTH_DAYS, VIP_MONTH_PRICE_STARS
        title = "Aylıq VIP (30 Gün)"

    await query.message.answer_invoice(
        title=title,
        description="Limitsiz səsli və video mesaj tərcüməsi + 5 dəqiqəyə qədər uzun səslər.",
        payload=f"vip_{days}d_{query.from_user.id}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=title, amount=price)],
    )
    await query.answer()

@router.pre_checkout_query()
async def on_pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=True)

@router.message(F.successful_payment)
async def on_successful_payment(message: Message):
    payment = message.successful_payment
    payload = payment.invoice_payload or ""
    days = VIP_WEEK_DAYS if payload.startswith(f"vip_{VIP_WEEK_DAYS}d_") else VIP_MONTH_DAYS
    await activate_vip(message.from_user.id, payment.telegram_payment_charge_id, payment.total_amount, days)
    await message.answer(f"🎉 Təbriklər! <b>{days} günlük VIP abunəliyiniz</b> aktivləşdi!")

@router.callback_query(F.data.startswith("tts:"))
async def cb_tts(query: CallbackQuery):
    try:
        cache_id = int(query.data.split(":")[1])
    except (IndexError, ValueError):
        await query.answer()
        return

    cached = await get_tts_cache(cache_id)
    if not cached:
        await query.answer("Bu mətn köhnəlib, yenidən tərcümə edin.", show_alert=True)
        return

    text, lang_code = cached
    await query.answer("🔊 Səs hazırlanır...")
    file_path = None
    try:
        file_path, is_ogg = await generate_tts_file(text, lang_code)
        if is_ogg:
            await query.message.reply_voice(FSInputFile(file_path))
        else:
            await query.message.reply_audio(FSInputFile(file_path), title="Voice Translation")
    except Exception as e:
        logger.exception(f"TTS düyməsi xətası: {e}")
        await query.message.reply("⚠️ Səs hazırlanarkən xəta baş verdi.")
    finally:
        if file_path and os.path.exists(file_path):
            shutil.rmtree(os.path.dirname(file_path), ignore_errors=True)

@router.message()
async def handle_all_messages(message: Message, bot: Bot):
    if not message.from_user:
        return

    is_group = message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)
    msg_text = message.text or message.caption or ""

    if is_group:
        if not message.reply_to_message or f"@{BOT_USERNAME.lower()}" not in msg_text.lower():
            return
        target_msg = message.reply_to_message
    else:
        target_msg = message

    user = await get_user(message.from_user.id)
    await process_translation(message, target_msg, bot, user, user["lang_code"])

# ================= RENDER PORT SERVERİ VƏ İŞƏ SALMA =================
async def health_check(request):
    return web.Response(text="Bot is alive!")

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    logger.info(f"Web server port {port} üzərində işə düşdü.")

async def main():
    global BOT_USERNAME
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN təyin edilməyib!")
    if not GROQ_API_KEY:
        raise ValueError("GROQ_API_KEY təyin edilməyib!")
    if not DATABASE_URL:
        raise ValueError("DATABASE_URL təyin edilməyib!")

    await init_db()
    await start_web_server()

    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await bot.delete_webhook(drop_pending_updates=True)
    me = await bot.get_me()
    BOT_USERNAME = me.username

    await bot.set_my_commands([
        BotCommand(command="start", description="⚙️ Bütün dillər və Voice ayarları"),
        BotCommand(command="az", description="🇦🇿 Azərbaycanca çevir"),
        BotCommand(command="tr", description="🇹🇷 Türkçe çevir"),
        BotCommand(command="ru", description="🇷🇺 Rusca çevir"),
        BotCommand(command="en", description="🇬🇧 İngiliscə çevir"),
        BotCommand(command="ng", description="🇳🇬 Nigerian Pidgin çevir"),
        BotCommand(command="hi", description="🇮🇳 Hindi çevir"),
        BotCommand(command="id", description="🇮🇩 İndoneziyaca çevir"),
        BotCommand(command="es", description="🇪🇸 İspanca çevir"),
        BotCommand(command="ar", description="🇸🇦 Ərəbcə çevir"),
        BotCommand(command="de", description="🇩🇪 Almanca çevir"),
    ])

    logger.info(f"Bot işə düşdü: @{BOT_USERNAME} (FFmpeg: {bool(get_ffmpeg_path())})")
    dp = Dispatcher()
    dp.include_router(router)
    try:
        await dp.start_polling(bot)
    finally:
        if db_pool:
            await db_pool.close()

if __name__ == "__main__":
    asyncio.run(main())
