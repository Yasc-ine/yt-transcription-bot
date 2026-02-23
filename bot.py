"""
YouTube Transcription Telegram Bot
-----------------------------------
Send a YouTube URL → pick a language → get the full transcript.
Uses yt-dlp to extract subtitle URLs and requests to download them.
"""

import os
import re
import json
import logging

import requests as http_requests
import yt_dlp
from dotenv import load_dotenv
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# ── Config ───────────────────────────────────────────────────────────────────

load_dotenv()
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN is not set. Create a .env file.")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

TELEGRAM_MAX_LENGTH = 4096

# Human-readable names for common language codes
LANG_NAMES = {
    "en": "🇬🇧 English",
    "en-US": "🇺🇸 English (US)",
    "en-GB": "🇬🇧 English (UK)",
    "fr": "🇫🇷 French",
    "ar": "🇸🇦 Arabic",
    "es": "🇪🇸 Spanish",
    "de": "🇩🇪 German",
    "pt": "🇵🇹 Portuguese",
    "ru": "🇷🇺 Russian",
    "it": "🇮🇹 Italian",
    "ja": "🇯🇵 Japanese",
    "ko": "🇰🇷 Korean",
    "zh": "🇨🇳 Chinese",
    "zh-Hans": "🇨🇳 Chinese (Simplified)",
    "zh-Hant": "🇹🇼 Chinese (Traditional)",
    "hi": "🇮🇳 Hindi",
    "tr": "🇹🇷 Turkish",
    "nl": "🇳🇱 Dutch",
    "pl": "🇵🇱 Polish",
    "sv": "🇸🇪 Swedish",
    "vi": "🇻🇳 Vietnamese",
    "id": "🇮🇩 Indonesian",
    "th": "🇹🇭 Thai",
    "uk": "🇺🇦 Ukrainian",
    "cs": "🇨🇿 Czech",
    "ro": "🇷🇴 Romanian",
    "el": "🇬🇷 Greek",
    "hu": "🇭🇺 Hungarian",
    "da": "🇩🇰 Danish",
    "fi": "🇫🇮 Finnish",
    "no": "🇳🇴 Norwegian",
    "he": "🇮🇱 Hebrew",
    "ms": "🇲🇾 Malay",
    "fil": "🇵🇭 Filipino",
    "bn": "🇧🇩 Bengali",
    "ta": "🇮🇳 Tamil",
    "ur": "🇵🇰 Urdu",
    "fa": "🇮🇷 Persian",
}

# Priority order for displaying languages at the top
PRIORITY_LANGS = ["en", "en-US", "en-GB", "fr", "ar", "es", "de", "pt", "ru"]

# ── Helpers ──────────────────────────────────────────────────────────────────

YT_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?"
    r"(?:youtube\.com/watch\?[^\s]*v=|youtu\.be/|youtube\.com/shorts/)"
    r"([A-Za-z0-9_-]{11})"
)


def extract_video_id(text: str) -> str | None:
    """Return the 11-char YouTube video ID from *text*, or None."""
    match = YT_URL_RE.search(text)
    return match.group(1) if match else None


def get_available_languages(video_id: str) -> dict:
    """
    Return a dict with keys 'manual' and 'auto', each mapping
    language codes to their subtitle format list.
    """
    url = f"https://www.youtube.com/watch?v={video_id}"
    ydl_opts = {"skip_download": True, "quiet": True, "no_warnings": True}

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    return {
        "manual": info.get("subtitles") or {},
        "auto": info.get("automatic_captions") or {},
    }


def get_subtitle_url(formats: list[dict]) -> str | None:
    """Pick the best subtitle URL from a list of format dicts."""
    for fmt_pref in ["json3", "vtt", "srv1"]:
        for f in formats:
            if f.get("ext") == fmt_pref:
                return f["url"]
    return formats[0]["url"] if formats else None


def _parse_json3(raw: str) -> str:
    """Extract plain text from YouTube json3 subtitle format."""
    data = json.loads(raw)
    events = data.get("events", [])
    lines = []
    for event in events:
        segs = event.get("segs")
        if segs:
            text = "".join(s.get("utf8", "") for s in segs).strip()
            if text and text != "\n":
                lines.append(text)
    return " ".join(lines)


def _parse_vtt(raw: str) -> str:
    """Extract plain text from a VTT subtitle string."""
    lines = raw.split("\n")
    text_lines = []
    for line in lines:
        line = line.strip()
        if (
            not line
            or line.startswith("WEBVTT")
            or line.startswith("Kind:")
            or line.startswith("Language:")
            or "-->" in line
            or line.startswith("NOTE")
        ):
            continue
        clean = re.sub(r"<[^>]+>", "", line)
        if clean.strip():
            text_lines.append(clean.strip())
    deduped = []
    for line in text_lines:
        if not deduped or line != deduped[-1]:
            deduped.append(line)
    return " ".join(deduped)


def fetch_transcript(sub_url: str) -> str:
    """Download and parse a subtitle file from *sub_url*."""
    resp = http_requests.get(sub_url, timeout=30)
    resp.raise_for_status()
    raw = resp.text

    if sub_url.endswith("json3") or "fmt=json3" in sub_url:
        transcript = _parse_json3(raw)
    elif "fmt=vtt" in sub_url or sub_url.endswith(".vtt"):
        transcript = _parse_vtt(raw)
    else:
        try:
            transcript = _parse_json3(raw)
        except (json.JSONDecodeError, KeyError):
            transcript = _parse_vtt(raw)

    return transcript.strip()


def split_message(text: str, limit: int = TELEGRAM_MAX_LENGTH) -> list[str]:
    """Split *text* into chunks that each fit Telegram's message-size limit."""
    chunks: list[str] = []
    while text:
        if len(text) <= limit:
            chunks.append(text)
            break
        split_pos = text.rfind("\n", 0, limit)
        if split_pos == -1:
            split_pos = text.rfind(" ", 0, limit)
        if split_pos == -1:
            split_pos = limit
        chunks.append(text[:split_pos])
        text = text[split_pos:].lstrip("\n ")
    return chunks


def lang_display_name(code: str) -> str:
    """Return a human-readable label for a language code."""
    return LANG_NAMES.get(code, code)


def build_language_keyboard(
    manual_langs: list[str], auto_langs: list[str], video_id: str
) -> InlineKeyboardMarkup:
    """Build an inline keyboard with available languages."""
    buttons: list[list[InlineKeyboardButton]] = []

    # Deduplicate: if a language has manual subs, skip it from auto
    auto_only = [l for l in auto_langs if l not in manual_langs]

    # Collect all unique language entries as (code, source) pairs
    entries: list[tuple[str, str]] = []
    for lang in manual_langs:
        entries.append((lang, "manual"))
    for lang in auto_only:
        entries.append((lang, "auto"))

    # Sort: priority languages first, then alphabetical
    def sort_key(entry: tuple[str, str]) -> tuple[int, str]:
        code, _ = entry
        if code in PRIORITY_LANGS:
            return (0, str(PRIORITY_LANGS.index(code)).zfill(3))
        return (1, lang_display_name(code))

    entries.sort(key=sort_key)

    # Limit to 30 languages to avoid a massive keyboard
    entries = entries[:30]

    # Build rows of 2 buttons each
    row: list[InlineKeyboardButton] = []
    for code, source in entries:
        label = lang_display_name(code)
        if source == "auto":
            label += " (auto)"
        callback_data = f"lang:{video_id}:{source}:{code}"
        row.append(InlineKeyboardButton(label, callback_data=callback_data))
        if len(row) == 2:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    return InlineKeyboardMarkup(buttons)


# ── Bot handlers ─────────────────────────────────────────────────────────────


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command."""
    await update.message.reply_text(
        "👋 *YouTube Transcription Bot*\n\n"
        "Send me a YouTube video URL and I'll fetch its transcript.\n"
        "You'll be able to choose the language!\n\n"
        "Supported URL formats:\n"
        "• `https://www.youtube.com/watch?v=VIDEO_ID`\n"
        "• `https://youtu.be/VIDEO_ID`\n"
        "• `https://youtube.com/shorts/VIDEO_ID`",
        parse_mode="Markdown",
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle an incoming message – find a YouTube URL and show available languages."""
    text = update.message.text or ""
    video_id = extract_video_id(text)

    if not video_id:
        await update.message.reply_text(
            "⚠️ I couldn't find a valid YouTube URL in your message.\n"
            "Please send a link like:\n"
            "`https://www.youtube.com/watch?v=dQw4w9WgXcQ`",
            parse_mode="Markdown",
        )
        return

    processing_msg = await update.message.reply_text(
        "⏳ Fetching available languages …"
    )

    try:
        langs = get_available_languages(video_id)
    except Exception as exc:
        logger.exception("Error fetching languages for %s", video_id)
        await processing_msg.edit_text(
            f"❌ Could not fetch video info:\n`{exc}`", parse_mode="Markdown"
        )
        return

    manual_langs = list(langs["manual"].keys())
    auto_langs = list(langs["auto"].keys())

    if not manual_langs and not auto_langs:
        await processing_msg.edit_text(
            "❌ No subtitles or captions available for this video."
        )
        return

    # Store subtitle data in context for the callback
    context.user_data[f"subs:{video_id}"] = langs

    keyboard = build_language_keyboard(manual_langs, auto_langs, video_id)
    await processing_msg.edit_text(
        "🌐 *Choose a language for the transcript:*",
        reply_markup=keyboard,
        parse_mode="Markdown",
    )


async def handle_language_choice(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Handle when a user clicks a language button."""
    query = update.callback_query
    await query.answer()

    # Parse callback_data → "lang:{video_id}:{source}:{code}"
    parts = query.data.split(":", 3)
    if len(parts) != 4 or parts[0] != "lang":
        return

    _, video_id, source, lang_code = parts

    await query.edit_message_text(
        f"⏳ Fetching transcript in *{lang_display_name(lang_code)}* …",
        parse_mode="Markdown",
    )

    try:
        # Get subtitle data from context or re-fetch
        langs = context.user_data.get(f"subs:{video_id}")
        if not langs:
            langs = get_available_languages(video_id)

        sub_source = langs.get(source, {})
        formats = sub_source.get(lang_code, [])

        if not formats:
            await query.edit_message_text(
                "❌ This language is no longer available. Please try again."
            )
            return

        sub_url = get_subtitle_url(formats)
        if not sub_url:
            await query.edit_message_text("❌ Could not find a subtitle URL.")
            return

        transcript_text = fetch_transcript(sub_url)
    except Exception as exc:
        logger.exception("Error fetching transcript for %s in %s", video_id, lang_code)
        await query.edit_message_text(
            f"❌ Something went wrong:\n`{exc}`", parse_mode="Markdown"
        )
        return

    if not transcript_text:
        await query.edit_message_text("❌ The transcript appears to be empty.")
        return

    # Clean up stored subtitle data
    context.user_data.pop(f"subs:{video_id}", None)

    # Send the transcript
    chunks = split_message(transcript_text)
    await query.edit_message_text(chunks[0])
    for chunk in chunks[1:]:
        await query.message.reply_text(chunk)


# ── Main ─────────────────────────────────────────────────────────────────────


def main() -> None:
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(
        CallbackQueryHandler(handle_language_choice, pattern=r"^lang:")
    )
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    logger.info("Bot is running …")
    app.run_polling()


if __name__ == "__main__":
    main()
