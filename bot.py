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

# Tərcümə dilləri: (kod, bayraq + ad, AI üçün tam ad, edge-tts səs kodu)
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

# ================= ÇOXDİLLİ İNTERFEYS (HƏR KƏSƏ ÖZ DİLİNDƏ) =================
UI_TEXTS = {
    "en": {
        "welcome": (
            "🌍 <b>Welcome to Voice & Text Translator Bot!</b>\n\n"
            "🎯 Current language: <b>{lang_label}</b>\n"
            "🎙 Free voice translations: <b>{remaining}</b>\n\n"
            "📌 <b>How to use:</b>\n"
            "• <b>In groups:</b> Reply to any text or voice message and pick <code>/en</code>, <code>/ru</code>, <code>/tr</code>, <code>/az</code>, <code>/ng</code> (or tag <code>@{bot}</code>).\n"
            "• <b>In private chat:</b> Send or forward any text, voice, or video note here!\n\n"
            "Choose your target language and <b>Voice</b> settings below:"
        ),
        "unlimited_vip": "Unlimited (VIP — {days}d left)",
        "more_langs": "➕ More languages ➡️",
        "back_langs": "⬅️ Main languages",
        "voice_on": "🔊 Voice reply: ON ✅",
        "voice_off": "🔇 Voice reply: OFF ❌",
        "vip_active": "⭐ VIP Active ({days}d) — Extend ➕",
        "vip_week_btn": "⭐ Weekly VIP — 7 days ({price} ⭐️)",
        "vip_month_btn": "💎 Monthly VIP — 30 days ({price} ⭐️)",
        "btn_speak": "🔊 Listen (Voice)",
        "btn_change_lang": "🌐 Change language",
        "translated_hdr": "Translation:",
        "listening": "🎙 <i>Listening and translating...</i>",
        "translating": "⏳ <i>Translating...</i>",
        "err_short": "⚠️ Audio is too short or empty.",
        "err_dur": "⚠️ Audio limit exceeded (Max: {max_sec}s).",
        "err_limit": "🔒 Your free voice limit (5/5) is used up.\nChoose a VIP plan below for unlimited voice translations:",
        "err_empty_voice": "⚠️ Could not hear clear speech. Please try again.",
        "err_no_text": "Please send text or a voice message to translate.",
        "err_long": "⚠️ Text is too long (Max {max_len} chars).",
        "err_generic": "⚠️ Error: {err}",
        "err_tts": "⚠️ Could not generate voice audio.",
        "err_tts_old": "This text expired, please translate again.",
        "err_old_lang": "⚠️ Language unavailable, press /start.",
        "toast_lang": "✅ Language set: {lang}. Now send text or voice!",
        "toast_voice_on": "Voice reply turned ON 🔊",
        "toast_voice_off": "Voice reply turned OFF 🔇",
        "toast_group_cfg": "Open @{bot} in private chat and send /start to change language!",
        "toast_tts_wait": "🔊 Preparing voice...",
        "vip_extend_msg": "⭐ Choose a plan to extend your VIP:",
        "vip_desc": "Unlimited voice & video note translations + up to 5 min audio.",
        "vip_week_title": "Weekly VIP (7 Days)",
        "vip_month_title": "Monthly VIP (30 Days)",
        "vip_done": "🎉 Congratulations! Your <b>{days}-day VIP</b> is now active!",
        "paysupport": "💳 For payment support, please contact the bot administrator.",
        "quick_set": "✅ Language set to <b>{lang}</b>!\nSend text/voice here or reply in a group with <code>/{cmd}</code>.",
    },
    "az": {
        "welcome": (
            "🌍 <b>Tərcüməçi Botuna xoş gəlmisiniz!</b>\n\n"
            "🎯 Hazırkı diliniz: <b>{lang_label}</b>\n"
            "🎙 Pulsuz səs tərcüməsi: <b>{remaining}</b>\n\n"
            "📌 <b>Necə istifadə etməli?</b>\n"
            "• <b>Qrupda:</b> İstənilən mesaja/səsə <b>Cavabla (Reply)</b> edib menyudan <code>/az</code>, <code>/tr</code>, <code>/ru</code>, <code>/en</code>, <code>/ng</code> seçin (və ya <code>@{bot}</code> yazın).\n"
            "• <b>Şəxsi çatda:</b> Mətn və ya səsli mesaj göndərin/yönləndirin!\n\n"
            "Aşağıdan əsas dilinizi və <b>Voice</b> ayarını seçin:"
        ),
        "unlimited_vip": "Limitsiz (VIP — {days} gün)",
        "more_langs": "➕ Digər dillər ➡️",
        "back_langs": "⬅️ Əsas dillər",
        "voice_on": "🔊 Səsli cavab (Voice): Açıq ✅",
        "voice_off": "🔇 Səsli cavab (Voice): Bağlı ❌",
        "vip_active": "⭐ VIP aktivdir ({days} gün) — Uzat ➕",
        "vip_week_btn": "⭐ Həftəlik VIP — 7 gün ({price} ⭐️)",
        "vip_month_btn": "💎 Aylıq VIP — 30 gün ({price} ⭐️)",
        "btn_speak": "🔊 Səsləndir (Voice)",
        "btn_change_lang": "🌐 Dili dəyiş",
        "translated_hdr": "Tərcümə:",
        "listening": "🎙 <i>Dinlənilir və tərcümə olunur...</i>",
        "translating": "⏳ <i>Tərcümə olunur...</i>",
        "err_short": "⚠️ Səs çox qısadır və ya boşdur.",
        "err_dur": "⚠️ Səs limiti aşıldı (Maksimum: {max_sec} saniyə).",
        "err_limit": "🔒 Pulsuz səsli tərcümə limitiniz (5/5) bitdi.\nLimitsiz davam etmək üçün VIP paketi seçin:",
        "err_empty_voice": "⚠️ Səs aydın eşidilmədi, zəhmət olmasa yenidən cəhd edin.",
        "err_no_text": "Zəhmət olmasa tərcümə üçün mətn və ya səsli mesaj göndərin.",
        "err_long": "⚠️ Mətn çox uzundur (Maksimum {max_len} simvol).",
        "err_generic": "⚠️ Xəta baş verdi: {err}",
        "err_tts": "⚠️ Səs hazırlanarkən xəta baş verdi.",
        "err_tts_old": "Bu mətn köhnəlib, yenidən tərcümə edin.",
        "err_old_lang": "⚠️ Bu dil köhnəlib, /start ilə yeniləyin.",
        "toast_lang": "✅ Dil seçildi: {lang}. İndi mətn və ya səs atın!",
        "toast_voice_on": "Səsli cavab açıldı 🔊",
        "toast_voice_off": "Səsli cavab bağlandı 🔇",
        "toast_group_cfg": "Dili dəyişmək üçün @{bot} çatında /start yazın!",
        "toast_tts_wait": "🔊 Səs hazırlanır...",
        "vip_extend_msg": "⭐ VIP müddətini uzatmaq üçün paket seçin:",
        "vip_desc": "Limitsiz səsli və video mesaj tərcüməsi + 5 dəqiqəyə qədər uzun səslər.",
        "vip_week_title": "Həftəlik VIP (7 Gün)",
        "vip_month_title": "Aylıq VIP (30 Gün)",
        "vip_done": "🎉 Təbriklər! <b>{days} günlük VIP abunəliyiniz</b> aktivləşdi!",
        "paysupport": "💳 Ödənişlə bağlı suallarınız üçün adminlə əlaqə saxlayın.",
        "quick_set": "✅ Dil <b>{lang}</b> olaraq seçildi!\nİndi mətn/səs göndərin və ya qrupda yanıt verib <code>/{cmd}</code> basın.",
    },
    "tr": {
        "welcome": (
            "🌍 <b>Sesli ve Yazılı Çeviri Botuna Hoş Geldiniz!</b>\n\n"
            "🎯 Seçili diliniz: <b>{lang_label}</b>\n"
            "🎙 Ücretsiz ses çevirisi: <b>{remaining}</b>\n\n"
            "📌 <b>Nasıl kullanılır?</b>\n"
            "• <b>Gruplarda:</b> Herhangi bir mesaja veya sese <b>Yanıtla (Reply)</b> deyip <code>/tr</code>, <code>/en</code>, <code>/ru</code>, <code>/az</code> seçin (veya <code>@{bot}</code> etiketleyin).\n"
            "• <b>Özel sohbette:</b> Metin veya sesli mesaj gönderin/iletin!\n\n"
            "Aşağıdan dilinizi ve <b>Voice</b> ayarını seçin:"
        ),
        "unlimited_vip": "Sınırsız (VIP — {days} gün)",
        "more_langs": "➕ Diğer diller ➡️",
        "back_langs": "⬅️ Ana diller",
        "voice_on": "🔊 Sesli yanıt (Voice): Açık ✅",
        "voice_off": "🔇 Sesli yanıt (Voice): Kapalı ❌",
        "vip_active": "⭐ VIP Aktif ({days} gün) — Uzat ➕",
        "vip_week_btn": "⭐ Haftalık VIP — 7 gün ({price} ⭐️)",
        "vip_month_btn": "💎 Aylık VIP — 30 gün ({price} ⭐️)",
        "btn_speak": "🔊 Seslendir (Voice)",
        "btn_change_lang": "🌐 Dili değiştir",
        "translated_hdr": "Çeviri:",
        "listening": "🎙 <i>Dinleniyor ve çevriliyor...</i>",
        "translating": "⏳ <i>Çevriliyor...</i>",
        "err_short": "⚠️ Ses çok kısa veya boş.",
        "err_dur": "⚠️ Ses süresi sınırı aşıldı (Maksimum: {max_sec} sn).",
        "err_limit": "🔒 Ücretsiz sesli çeviri hakkınız (5/5) doldu.\nSınırsız devam etmek için VIP paketi seçin:",
        "err_empty_voice": "⚠️ Ses net anlaşılamadı, lütfen tekrar deneyin.",
        "err_no_text": "Lütfen çeviri için metin veya sesli mesaj gönderin.",
        "err_long": "⚠️ Metin çok uzun (Maksimum {max_len} karakter).",
        "err_generic": "⚠️ Hata oluştu: {err}",
        "err_tts": "⚠️ Ses oluşturulurken hata oluştu.",
        "err_tts_old": "Bu metin eskidi, lütfen tekrar çevirin.",
        "err_old_lang": "⚠️ Dil bulunamadı, /start yazın.",
        "toast_lang": "✅ Dil seçildi: {lang}. Şimdi metin veya ses gönderin!",
        "toast_voice_on": "Sesli yanıt açıldı 🔊",
        "toast_voice_off": "Sesli yanıt kapatıldı 🔇",
        "toast_group_cfg": "Dili değiştirmek için @{bot} özel sohbetinde /start yazın!",
        "toast_tts_wait": "🔊 Ses hazırlanıyor...",
        "vip_extend_msg": "⭐ VIP süresini uzatmak için paket seçin:",
        "vip_desc": "Sınırsız sesli ve görüntülü mesaj çevirisi + 5 dakikaya kadar sesler.",
        "vip_week_title": "Haftalık VIP (7 Gün)",
        "vip_month_title": "Aylık VIP (30 Gün)",
        "vip_done": "🎉 Tebrikler! <b>{days} günlük VIP üyeliğiniz</b> aktifleşti!",
        "paysupport": "💳 Ödeme desteği için yönetici ile iletişime geçin.",
        "quick_set": "✅ Dil <b>{lang}</b> olarak ayarlandı!\nŞimdi metin/ses gönderin veya grupta yanıtlayıp <code>/{cmd}</code> seçin.",
    },
    "ru": {
        "welcome": (
            "🌍 <b>Добро пожаловать в бот-переводчик!</b>\n\n"
            "🎯 Выбранный язык: <b>{lang_label}</b>\n"
            "🎙 Бесплатных голосовых переводов: <b>{remaining}</b>\n\n"
            "📌 <b>Как пользоваться?</b>\n"
            "• <b>В группах:</b> Ответьте (Reply) на любое сообщение или голос и выберите <code>/ru</code>, <code>/en</code>, <code>/tr</code>, <code>/az</code> (или упомяните <code>@{bot}</code>).\n"
            "• <b>В личке:</b> Просто отправьте или перешлите текст/голосовое сюда!\n\n"
            "Выберите язык перевода и настройки <b>Voice</b> ниже:"
        ),
        "unlimited_vip": "Безлимит (VIP — {days} дн.)",
        "more_langs": "➕ Другие языки ➡️",
        "back_langs": "⬅️ Основные языки",
        "voice_on": "🔊 Голосовой ответ: Вкл ✅",
        "voice_off": "🔇 Голосовой ответ: Выкл ❌",
        "vip_active": "⭐ VIP активен ({days} дн.) — Продлить ➕",
        "vip_week_btn": "⭐ VIP на неделю — 7 дней ({price} ⭐️)",
        "vip_month_btn": "💎 VIP на месяц — 30 дней ({price} ⭐️)",
        "btn_speak": "🔊 Озвучить (Voice)",
        "btn_change_lang": "🌐 Сменить язык",
        "translated_hdr": "Перевод:",
        "listening": "🎙 <i>Слушаю и перевожу...</i>",
        "translating": "⏳ <i>Перевожу...</i>",
        "err_short": "⚠️ Аудио слишком короткое или пустое.",
        "err_dur": "⚠️ Превышен лимит длины аудио (Макс: {max_sec} сек).",
        "err_limit": "🔒 Бесплатные голосовые переводы (5/5) закончились.\nВыберите VIP тариф для безлимита:",
        "err_empty_voice": "⚠️ Речь не распознана, попробуйте ещё раз.",
        "err_no_text": "Отправьте текст или голосовое сообщение для перевода.",
        "err_long": "⚠️ Текст слишком длинный (Макс. {max_len} символов).",
        "err_generic": "⚠️ Ошибка: {err}",
        "err_tts": "⚠️ Не удалось озвучить текст.",
        "err_tts_old": "Текст устарел, переведите заново.",
        "err_old_lang": "⚠️ Язык устарел, нажмите /start.",
        "toast_lang": "✅ Язык выбран: {lang}. Отправьте текст или голос!",
        "toast_voice_on": "Голосовой ответ включён 🔊",
        "toast_voice_off": "Голосовой ответ выключен 🔇",
        "toast_group_cfg": "Чтобы сменить язык, напишите /start в ЛС @{bot}!",
        "toast_tts_wait": "🔊 Записываю голос...",
        "vip_extend_msg": "⭐ Выберите тариф для продления VIP:",
        "vip_desc": "Безлимитный перевод голосовых и кружочков + аудио до 5 минут.",
        "vip_week_title": "VIP на 7 дней",
        "vip_month_title": "VIP на 30 дней",
        "vip_done": "🎉 Поздравляем! Ваш <b>VIP на {days} дней</b> активирован!",
        "paysupport": "💳 По вопросам оплаты обратитесь к администратору.",
        "quick_set": "✅ Выбран язык: <b>{lang}</b>!\nОтправьте текст/голос сюда или ответьте в группе командой <code>/{cmd}</code>.",
    },
    "es": {
        "welcome": (
            "🌍 <b>¡Bienvenido al Bot Traductor de Voz y Texto!</b>\n\n"
            "🎯 Idioma actual: <b>{lang_label}</b>\n"
            "🎙 Traducciones de voz gratis: <b>{remaining}</b>\n\n"
            "📌 <b>Cómo usar:</b>\n"
            "• <b>En grupos:</b> Responde a cualquier mensaje o audio y elige <code>/es</code>, <code>/en</code>, <code>/pt</code> (o menciona <code>@{bot}</code>).\n"
            "• <b>En privado:</b> ¡Envía o reenvía cualquier texto o audio aquí!\n\n"
            "Elige tu idioma y ajustes de <b>Voice</b> abajo:"
        ),
        "unlimited_vip": "Ilimitado (VIP — {days}d)",
        "more_langs": "➕ Más idiomas ➡️",
        "back_langs": "⬅️ Idiomas principales",
        "voice_on": "🔊 Respuesta de voz: SÍ ✅",
        "voice_off": "🔇 Respuesta de voz: NO ❌",
        "vip_active": "⭐ VIP Activo ({days}d) — Ampliar ➕",
        "vip_week_btn": "⭐ VIP Semanal — 7 días ({price} ⭐️)",
        "vip_month_btn": "💎 VIP Mensual — 30 días ({price} ⭐️)",
        "btn_speak": "🔊 Escuchar (Voice)",
        "btn_change_lang": "🌐 Cambiar idioma",
        "translated_hdr": "Traducción:",
        "listening": "🎙 <i>Escuchando y traduciendo...</i>",
        "translating": "⏳ <i>Traduciendo...</i>",
        "err_limit": "🔒 Límite gratuito de voz alcanzado (5/5).\nElige un plan VIP abajo:",
        "toast_lang": "✅ Idioma elegido: {lang}. ¡Envía texto o audio!",
        "vip_done": "🎉 ¡Felicidades! Tu <b>VIP de {days} días</b> está activo.",
    },
    "pt": {
        "welcome": (
            "🌍 <b>Bem-vindo ao Bot Tradutor de Voz e Texto!</b>\n\n"
            "🎯 Idioma atual: <b>{lang_label}</b>\n"
            "🎙 Traduções de voz grátis: <b>{remaining}</b>\n\n"
            "📌 <b>Como usar:</b>\n"
            "• <b>Nos grupos:</b> Responda a qualquer mensagem ou áudio e escolha <code>/pt</code>, <code>/en</code>, <code>/es</code> (ou marque <code>@{bot}</code>).\n"
            "• <b>No privado:</b> Envie ou encaminhe qualquer texto ou áudio aqui!\n\n"
            "Escolha seu idioma e configurações de <b>Voice</b> abaixo:"
        ),
        "unlimited_vip": "Ilimitado (VIP — {days}d)",
        "more_langs": "➕ Mais idiomas ➡️",
        "back_langs": "⬅️ Idiomas principais",
        "voice_on": "🔊 Resposta em voz: ON ✅",
        "voice_off": "🔇 Resposta em voz: OFF ❌",
        "vip_active": "⭐ VIP Ativo ({days}d) — Estender ➕",
        "vip_week_btn": "⭐ VIP Semanal — 7 dias ({price} ⭐️)",
        "vip_month_btn": "💎 VIP Mensal — 30 dias ({price} ⭐️)",
        "btn_speak": "🔊 Ouvir (Voice)",
        "btn_change_lang": "🌐 Mudar idioma",
        "translated_hdr": "Tradução:",
        "listening": "🎙 <i>Ouvindo e traduzindo...</i>",
        "translating": "⏳ <i>Traduzindo...</i>",
        "err_limit": "🔒 Seu limite gratuito de voz (5/5) acabou.\nEscolha um plano VIP abaixo:",
        "toast_lang": "✅ Idioma definido: {lang}. Envie texto ou áudio!",
        "vip_done": "🎉 Parabéns! Seu <b>VIP de {days} dias</b> está ativo!",
    },
    "ar": {
        "welcome": (
            "🌍 <b>مرحباً بك في بوت الترجمة الصوتية والنصية!</b>\n\n"
            "🎯 اللغة الحالية: <b>{lang_label}</b>\n"
            "🎙 الترجمات الصوتية المجانية: <b>{remaining}</b>\n\n"
            "📌 <b>كيفية الاستخدام:</b>\n"
            "• <b>في المجموعات:</b> قم بالرد على أي رسالة أو مقطع صوتي واختر <code>/ar</code> أو <code>/en</code> (أو اذكر <code>@{bot}</code>).\n"
            "• <b>في الخاص:</b> أرسل أو حوّل أي نص أو رسالة صوتية هنا!\n\n"
            "اختر لغتك وإعدادات <b>الصوت</b> أدناه:"
        ),
        "unlimited_vip": "غير محدود (VIP — {days} يوم)",
        "more_langs": "➕ لغات أخرى ➡️",
        "back_langs": "⬅️ اللغات الرئيسية",
        "voice_on": "🔊 الرد الصوتي: مفعل ✅",
        "voice_off": "🔇 الرد الصوتي: مغلق ❌",
        "vip_active": "⭐ VIP مفعل ({days} يوم) — تمديد ➕",
        "vip_week_btn": "⭐ VIP أسبوعي — 7 أيام ({price} ⭐️)",
        "vip_month_btn": "💎 VIP شهري — 30 يوم ({price} ⭐️)",
        "btn_speak": "🔊 استماع (صوت)",
        "btn_change_lang": "🌐 تغيير اللغة",
        "translated_hdr": "الترجمة:",
        "listening": "🎙 <i>جاري الاستماع والترجمة...</i>",
        "translating": "⏳ <i>جاري الترجمة...</i>",
        "err_limit": "🔒 انتهى حد الترجمة الصوتية المجانية (5/5).\nاختر باقة VIP للمتابعة بلا حدود:",
        "toast_lang": "✅ تم اختيار اللغة: {lang}. أرسل نصاً أو صوتاً الآن!",
        "vip_done": "🎉 تهانينا! تم تفعيل <b>VIP لمدة {days} يوم</b>!",
    },
    "id": {
        "welcome": (
            "🌍 <b>Selamat datang di Bot Penerjemah Suara & Teks!</b>\n\n"
            "🎯 Bahasa saat ini: <b>{lang_label}</b>\n"
            "🎙 Terjemahan suara gratis: <b>{remaining}</b>\n\n"
            "📌 <b>Cara menggunakan:</b>\n"
            "• <b>Di grup:</b> Balas pesan/suara lalu pilih <code>/id</code>, <code>/en</code> (atau tag <code>@{bot}</code>).\n"
            "• <b>Di chat pribadi:</b> Kirim atau teruskan teks atau pesan suara ke sini!\n\n"
            "Pilih bahasa dan pengaturan <b>Voice</b> di bawah:"
        ),
        "unlimited_vip": "Tanpa batas (VIP — {days}h)",
        "more_langs": "➕ Bahasa lainnya ➡️",
        "back_langs": "⬅️ Bahasa utama",
        "voice_on": "🔊 Balasan suara: ON ✅",
        "voice_off": "🔇 Balasan suara: OFF ❌",
        "vip_week_btn": "⭐ VIP Mingguan — 7 hari ({price} ⭐️)",
        "vip_month_btn": "💎 VIP Bulanan — 30 hari ({price} ⭐️)",
        "btn_speak": "🔊 Dengarkan (Voice)",
        "btn_change_lang": "🌐 Ganti bahasa",
        "translated_hdr": "Terjemahan:",
        "listening": "🎙 <i>Mendengarkan dan menerjemahkan...</i>",
        "translating": "⏳ <i>Menerjemahkan...</i>",
        "err_limit": "🔒 Batas suara gratis (5/5) habis.\nPilih paket VIP di bawah:",
        "toast_lang": "✅ Bahasa dipilih: {lang}. Kirim teks atau suara sekarang!",
        "vip_done": "🎉 Selamat! <b>VIP {days} hari</b> Anda aktif!",
    },
}

def detect_ui_lang(tg_lang: Optional[str]) -> str:
    if not tg_lang:
        return "en"
    base = tg_lang.lower().split("-")[0].split("_")[0]
    return base if base in UI_TEXTS else "en"

def detect_default_target_lang(tg_lang: Optional[str]) -> str:
    if not tg_lang:
        return "en"
    base = tg_lang.lower().split("-")[0].split("_")[0]
    return base if base in ALL_LANGS else "en"

def t(ui: str, key: str, **kwargs) -> str:
    lang_dict = UI_TEXTS.get(ui, UI_TEXTS["en"])
    template = lang_dict.get(key, UI_TEXTS["en"][key])
    return template.format(**kwargs) if kwargs else template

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
                lang_code TEXT DEFAULT 'en',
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

async def get_user(user_id: int, tg_lang: Optional[str] = None) -> dict:
    async with db_pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT user_id, lang_code, voice_enabled, free_voice_used, vip_until FROM translator_users WHERE user_id = $1",
            user_id,
        )
        if row:
            return dict(row)
        default_lang = detect_default_target_lang(tg_lang)
        await conn.execute(
            "INSERT INTO translator_users (user_id, lang_code) VALUES ($1, $2) ON CONFLICT (user_id) DO NOTHING",
            user_id, default_lang,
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
def build_vip_buttons(ui: str) -> list[list[InlineKeyboardButton]]:
    return [
        [InlineKeyboardButton(text=t(ui, "vip_week_btn", price=VIP_WEEK_PRICE_STARS), callback_data="buy_vip:7")],
        [InlineKeyboardButton(text=t(ui, "vip_month_btn", price=VIP_MONTH_PRICE_STARS), callback_data="buy_vip:30")],
    ]

def build_start_keyboard(user: dict, ui: str, page: int = 1) -> InlineKeyboardMarkup:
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
        rows.append([InlineKeyboardButton(text=t(ui, "more_langs"), callback_data="page:2")])
    else:
        rows.append([InlineKeyboardButton(text=t(ui, "back_langs"), callback_data="page:1")])

    voice_btn = t(ui, "voice_on") if user["voice_enabled"] else t(ui, "voice_off")
    rows.append([InlineKeyboardButton(text=voice_btn, callback_data=f"toggle_voice:{page}")])

    if is_vip(user):
        rows.append([InlineKeyboardButton(text=t(ui, "vip_active", days=vip_days_left(user)), callback_data="vip_plans")])
    else:
        rows.extend(build_vip_buttons(ui))

    return InlineKeyboardMarkup(inline_keyboard=rows)

def build_result_keyboard(cache_id: int, ui: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=t(ui, "btn_speak"), callback_data=f"tts:{cache_id}"),
            InlineKeyboardButton(text=t(ui, "btn_change_lang"), callback_data="open_settings"),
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
async def process_translation(message: Message, target_msg: Message, bot: Bot, user: dict, lang_code: str, ui: str):
    lang_info = ALL_LANGS.get(lang_code, ALL_LANGS["en"])
    _, lang_label, lang_en_name, _ = lang_info
    flag_only = lang_label.split(" ")[0]
    is_group = message.chat.type in (ChatType.GROUP, ChatType.SUPERGROUP)

    media_obj = target_msg.voice or target_msg.video_note or target_msg.audio
    if media_obj:
        duration = getattr(media_obj, "duration", 0) or 0
        if duration < 1:
            await message.reply(t(ui, "err_short"))
            return

        vip = is_vip(user)
        max_sec = MAX_VIP_VOICE_SEC if vip else MAX_FREE_VOICE_SEC
        if duration > max_sec:
            await message.reply(t(ui, "err_dur", max_sec=max_sec))
            return

        if not vip and user["free_voice_used"] >= FREE_VOICE_LIMIT:
            kb = InlineKeyboardMarkup(inline_keyboard=build_vip_buttons(ui))
            await message.reply(t(ui, "err_limit"), reply_markup=kb)
            return

        wait_msg = await message.reply(t(ui, "listening"))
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
                await wait_msg.edit_text(t(ui, "err_empty_voice"))
                return

            translated = await translate_text_groq(transcript[:MAX_TEXT_LEN], lang_en_name)
            if not vip:
                await increment_voice_used(user["user_id"])

            cache_id = await save_tts_cache(translated, lang_info[0])
            await wait_msg.edit_text(
                f"{flag_only} <b>{t(ui, 'translated_hdr')}</b>\n{html.escape(translated)}",
                reply_markup=build_result_keyboard(cache_id, ui),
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
            await wait_msg.edit_text(t(ui, "err_generic", err=html.escape(str(e)[:120])))
        return

    source_text = (target_msg.text or target_msg.caption or "").strip()
    if not source_text:
        if not is_group:
            await message.reply(t(ui, "err_no_text"))
        return

    if len(source_text) > MAX_TEXT_LEN:
        await message.reply(t(ui, "err_long", max_len=MAX_TEXT_LEN))
        return

    wait_msg = await message.reply(t(ui, "translating"))
    try:
        translated = await translate_text_groq(source_text, lang_en_name)
        cache_id = await save_tts_cache(translated, lang_info[0])
        await wait_msg.edit_text(
            f"{flag_only} <b>{t(ui, 'translated_hdr')}</b>\n{html.escape(translated)}",
            reply_markup=build_result_keyboard(cache_id, ui),
        )
    except Exception as e:
        logger.exception("Mətn tərcüməsi xətası")
        await wait_msg.edit_text(t(ui, "err_generic", err=html.escape(str(e)[:120])))

# ================= BOT HANDLERLƏRİ =================
router = Router()
BOT_USERNAME = ""

def start_text(user: dict, ui: str) -> str:
    lang_label = ALL_LANGS.get(user["lang_code"], ALL_LANGS["en"])[1]
    remaining = (
        t(ui, "unlimited_vip", days=vip_days_left(user))
        if is_vip(user)
        else f"{max(0, FREE_VOICE_LIMIT - user['free_voice_used'])}/{FREE_VOICE_LIMIT}"
    )
    return t(ui, "welcome", lang_label=lang_label, remaining=remaining, bot=BOT_USERNAME)

@router.message(CommandStart())
async def cmd_start(message: Message):
    ui = detect_ui_lang(message.from_user.language_code)
    user = await get_user(message.from_user.id, message.from_user.language_code)
    await message.answer(start_text(user, ui), reply_markup=build_start_keyboard(user, ui, page=1))

@router.message(Command("paysupport"))
async def cmd_paysupport(message: Message):
    ui = detect_ui_lang(message.from_user.language_code)
    await message.answer(t(ui, "paysupport"))

@router.message(Command(*QUICK_CMD_MAP.keys()))
async def cmd_quick_translate(message: Message, bot: Bot):
    if not message.from_user:
        return
    ui = detect_ui_lang(message.from_user.language_code)
    raw_cmd = (message.text or "").split()[0].lstrip("/").split("@")[0].lower()
    lang_code = QUICK_CMD_MAP.get(raw_cmd, "en")
    user = await get_user(message.from_user.id, message.from_user.language_code)

    if message.reply_to_message:
        await process_translation(message, message.reply_to_message, bot, user, lang_code, ui)
        return

    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1 and parts[1].strip():
        inline_text = parts[1].strip()
        if len(inline_text) > MAX_TEXT_LEN:
            await message.reply(t(ui, "err_long", max_len=MAX_TEXT_LEN))
            return
        _, lang_label, lang_en_name, _ = ALL_LANGS[lang_code]
        wait_msg = await message.reply(t(ui, "translating"))
        try:
            translated = await translate_text_groq(inline_text, lang_en_name)
            cache_id = await save_tts_cache(translated, lang_code)
            flag_only = lang_label.split(" ")[0]
            await wait_msg.edit_text(
                f"{flag_only} <b>{t(ui, 'translated_hdr')}</b>\n{html.escape(translated)}",
                reply_markup=build_result_keyboard(cache_id, ui),
            )
        except Exception as e:
            logger.exception("Sürətli komanda xətası")
            await wait_msg.edit_text(t(ui, "err_generic", err=html.escape(str(e)[:120])))
        return

    await set_user_lang(message.from_user.id, lang_code)
    lang_label = ALL_LANGS[lang_code][1]
    await message.reply(t(ui, "quick_set", lang=lang_label, cmd=raw_cmd))

@router.callback_query(F.data.startswith("page:"))
async def cb_page(query: CallbackQuery):
    ui = detect_ui_lang(query.from_user.language_code)
    try:
        page = int(query.data.split(":")[1])
    except (IndexError, ValueError):
        await query.answer()
        return
    user = await get_user(query.from_user.id, query.from_user.language_code)
    try:
        await query.message.edit_reply_markup(reply_markup=build_start_keyboard(user, ui, page=page))
    except TelegramBadRequest:
        pass
    await query.answer()

@router.callback_query(F.data.startswith("lang:"))
async def cb_set_lang(query: CallbackQuery):
    ui = detect_ui_lang(query.from_user.language_code)
    parts = query.data.split(":")
    if len(parts) < 3:
        await query.answer()
        return
    code, page_str = parts[1], parts[2]
    if code not in ALL_LANGS:
        await query.answer(t(ui, "err_old_lang"), show_alert=True)
        return
    try:
        page = int(page_str)
    except ValueError:
        page = 1

    await set_user_lang(query.from_user.id, code)
    user = await get_user(query.from_user.id, query.from_user.language_code)
    try:
        await query.message.edit_text(start_text(user, ui), reply_markup=build_start_keyboard(user, ui, page=page))
    except TelegramBadRequest:
        pass
    await query.answer(t(ui, "toast_lang", lang=ALL_LANGS[code][1]))

@router.callback_query(F.data.startswith("toggle_voice:"))
async def cb_toggle_voice(query: CallbackQuery):
    ui = detect_ui_lang(query.from_user.language_code)
    try:
        page = int(query.data.split(":")[1])
    except (IndexError, ValueError):
        page = 1
    enabled = await toggle_user_voice(query.from_user.id)
    user = await get_user(query.from_user.id, query.from_user.language_code)
    try:
        await query.message.edit_reply_markup(reply_markup=build_start_keyboard(user, ui, page=page))
    except TelegramBadRequest:
        pass
    await query.answer(t(ui, "toast_voice_on") if enabled else t(ui, "toast_voice_off"))

@router.callback_query(F.data == "open_settings")
async def cb_open_settings(query: CallbackQuery):
    ui = detect_ui_lang(query.from_user.language_code)
    user = await get_user(query.from_user.id, query.from_user.language_code)
    if query.message.chat.type == ChatType.PRIVATE:
        await query.message.answer(start_text(user, ui), reply_markup=build_start_keyboard(user, ui, page=1))
        await query.answer()
    else:
        await query.answer(t(ui, "toast_group_cfg", bot=BOT_USERNAME), show_alert=True)

@router.callback_query(F.data == "vip_plans")
async def cb_vip_plans(query: CallbackQuery):
    ui = detect_ui_lang(query.from_user.language_code)
    kb = InlineKeyboardMarkup(inline_keyboard=build_vip_buttons(ui))
    await query.message.answer(t(ui, "vip_extend_msg"), reply_markup=kb)
    await query.answer()

@router.callback_query(F.data.startswith("buy_vip:"))
async def cb_buy_vip(query: CallbackQuery):
    ui = detect_ui_lang(query.from_user.language_code)
    plan = query.data.split(":")[1]
    if plan == "7":
        days, price = VIP_WEEK_DAYS, VIP_WEEK_PRICE_STARS
        title = t(ui, "vip_week_title")
    else:
        days, price = VIP_MONTH_DAYS, VIP_MONTH_PRICE_STARS
        title = t(ui, "vip_month_title")

    await query.message.answer_invoice(
        title=title,
        description=t(ui, "vip_desc"),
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
    ui = detect_ui_lang(message.from_user.language_code)
    payment = message.successful_payment
    payload = payment.invoice_payload or ""
    days = VIP_WEEK_DAYS if payload.startswith(f"vip_{VIP_WEEK_DAYS}d_") else VIP_MONTH_DAYS
    await activate_vip(message.from_user.id, payment.telegram_payment_charge_id, payment.total_amount, days)
    await message.answer(t(ui, "vip_done", days=days))

@router.callback_query(F.data.startswith("tts:"))
async def cb_tts(query: CallbackQuery):
    ui = detect_ui_lang(query.from_user.language_code)
    try:
        cache_id = int(query.data.split(":")[1])
    except (IndexError, ValueError):
        await query.answer()
        return

    cached = await get_tts_cache(cache_id)
    if not cached:
        await query.answer(t(ui, "err_tts_old"), show_alert=True)
        return

    text, lang_code = cached
    await query.answer(t(ui, "toast_tts_wait"))
    file_path = None
    try:
        file_path, is_ogg = await generate_tts_file(text, lang_code)
        if is_ogg:
            await query.message.reply_voice(FSInputFile(file_path))
        else:
            await query.message.reply_audio(FSInputFile(file_path), title="Voice Translation")
    except Exception as e:
        logger.exception(f"TTS düyməsi xətası: {e}")
        await query.message.reply(t(ui, "err_tts"))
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

    ui = detect_ui_lang(message.from_user.language_code)
    user = await get_user(message.from_user.id, message.from_user.language_code)
    await process_translation(message, target_msg, bot, user, user["lang_code"], ui)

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

    # Qlobal (İngiliscə) + lokal (AZ, TR, RU) komanda menyuları
    await bot.set_my_commands([
        BotCommand(command="start", description="⚙️ Languages & Voice settings"),
        BotCommand(command="en", description="🇬🇧 Translate to English"),
        BotCommand(command="ru", description="🇷🇺 Translate to Russian"),
        BotCommand(command="tr", description="🇹🇷 Translate to Turkish"),
        BotCommand(command="az", description="🇦🇿 Translate to Azerbaijani"),
        BotCommand(command="ng", description="🇳🇬 Translate to Nigerian Pidgin"),
        BotCommand(command="hi", description="🇮🇳 Translate to Hindi"),
        BotCommand(command="id", description="🇮🇩 Translate to Indonesian"),
        BotCommand(command="es", description="🇪🇸 Translate to Spanish"),
        BotCommand(command="ar", description="🇸🇦 Translate to Arabic"),
        BotCommand(command="de", description="🇩🇪 Translate to German"),
    ])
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
    ], language_code="az")
    await bot.set_my_commands([
        BotCommand(command="start", description="⚙️ Tüm diller ve Voice ayarları"),
        BotCommand(command="tr", description="🇹🇷 Türkçeye çevir"),
        BotCommand(command="az", description="🇦🇿 Azerbaycancaya çevir"),
        BotCommand(command="en", description="🇬🇧 İngilizceye çevir"),
        BotCommand(command="ru", description="🇷🇺 Rusçaya çevir"),
        BotCommand(command="ng", description="🇳🇬 Nijerya Pidgin çevir"),
        BotCommand(command="hi", description="🇮🇳 Hintçeye çevir"),
        BotCommand(command="id", description="🇮🇩 Endonezceye çevir"),
        BotCommand(command="es", description="🇪🇸 İspanyolcaya çevir"),
        BotCommand(command="ar", description="🇸🇦 Arapçaya çevir"),
        BotCommand(command="de", description="🇩🇪 Almancaya çevir"),
    ], language_code="tr")
    await bot.set_my_commands([
        BotCommand(command="start", description="⚙️ Языки и настройки голоса"),
        BotCommand(command="ru", description="🇷🇺 Перевести на русский"),
        BotCommand(command="en", description="🇬🇧 Перевести на английский"),
        BotCommand(command="tr", description="🇹🇷 Перевести на турецкий"),
        BotCommand(command="az", description="🇦🇿 Перевести на азербайджанский"),
        BotCommand(command="ng", description="🇳🇬 Перевести на пиджин (Нигерия)"),
        BotCommand(command="hi", description="🇮🇳 Перевести на хинди"),
        BotCommand(command="id", description="🇮🇩 Перевести на индонезийский"),
        BotCommand(command="es", description="🇪🇸 Перевести на испанский"),
        BotCommand(command="ar", description="🇸🇦 Перевести на арабский"),
        BotCommand(command="de", description="🇩🇪 Перевести на немецкий"),
    ], language_code="ru")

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
