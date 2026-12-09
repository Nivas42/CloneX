# Copyright (C) 2024 @jithumon
#
# This file is part of clonebot.

import asyncio
import time
from collections import deque
from datetime import datetime
from sqlite3 import OperationalError

import pytz
from pyrogram import filters
from pyrogram.errors import FloodWait
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
)

from __main__ import bot, user
from clonebot import ADMINS, LOGGER
from clonebot.db.forward_sql import (
    get_dest_by_source,
    get_source_channels,
    init_database,
)

IST = pytz.timezone("Asia/Kolkata")

SOURCE_CHATS = []
file_groups = []

# Live statistics (kept in memory, reset when the bot restarts)
STATS = {"ok": 0, "failed": 0, "last": None, "start": time.time()}
PAIR_COUNTS = {}

# Remember recently handled messages so a post is never copied twice
# (this matters only if both the bot and the user session see the same chat).
_seen = set()
_seen_order = deque(maxlen=2000)


def _already_handled(chat_id, msg_id):
    key = (chat_id, msg_id)
    if key in _seen:
        return True
    if len(_seen_order) == _seen_order.maxlen:
        _seen.discard(_seen_order[0])
    _seen_order.append(key)
    _seen.add(key)
    return False


def _to_int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return int(x[0])


def _fmt(sec):
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m {s}s"
    return f"{m}m {s}s"


def _record(src, dst, ok):
    if ok:
        STATS["ok"] += 1
        PAIR_COUNTS[(src, dst)] = PAIR_COUNTS.get((src, dst), 0) + 1
        STATS["last"] = datetime.now(IST).strftime("%I:%M:%S %p - %d %B %Y")
    else:
        STATS["failed"] += 1


def _status_text():
    up = time.time() - STATS["start"]
    rate = STATS["ok"] / up * 3600 if up > 0 else 0
    lines = [
        "📡 **Live Forward Status**",
        "",
        f"Uptime: `{_fmt(up)}`",
        f"Forwarded: `{STATS['ok']}` | Failed: `{STATS['failed']}`",
        f"Rate: `{rate:.1f}` per hour",
        f"Last forwarded: `{STATS['last'] or 'nothing yet'}`",
        f"Sources watched: `{len(SOURCE_CHATS)}`",
    ]
    if PAIR_COUNTS:
        lines.append("")
        for (s, d), n in sorted(PAIR_COUNTS.items(), key=lambda kv: -kv[1])[:10]:
            lines.append(f"`{s}` → `{d}`: `{n}`")
    return "\n".join(lines)


_STATUS_KB = InlineKeyboardMarkup(
    [[InlineKeyboardButton("🔄 Refresh", callback_data="fwd_refresh")]]
)


@bot.on_message(filters.command("fwdstatus") & filters.user(ADMINS))
async def fwd_status(bot, message):
    await message.reply_text(_status_text(), quote=True, reply_markup=_STATUS_KB)


@bot.on_callback_query(filters.regex("^fwd_refresh$"))
async def fwd_refresh(bot, query):
    if query.from_user.id not in ADMINS:
        await query.answer("Not allowed", show_alert=True)
        return
    try:
        await query.message.edit_text(_status_text(), reply_markup=_STATUS_KB)
        await query.answer("Updated")
    except Exception:
        await query.answer("No change yet")


async def get_source():
    global SOURCE_CHATS
    while True:
        try:
            rows = await get_source_channels()
            new = sorted({_to_int(r) for r in rows})
            if new != SOURCE_CHATS:
                LOGGER.info("Forward sources updated: %s", new)
            SOURCE_CHATS = new
        except OperationalError:
            init_database()
        except Exception as e:
            LOGGER.error("Could not refresh forward sources: %s", e)
        await asyncio.sleep(60)


async def _handle(message, via):
    curr_chat = message.chat.id
    if curr_chat in SOURCE_CHATS:
        LOGGER.info(
            "Source post received: chat=%s msg=%s via=%s", curr_chat, message.id, via
        )
        if _already_handled(curr_chat, message.id):
            return
        dest_chats = await get_dest_by_source(curr_chat)

        for chat in dest_chats:
            await copy_message(message, chat)


# Bot client: works when the bot is a member/admin of the source chat.
@bot.on_message((filters.group | filters.channel), group=1)
async def file_copier(bot, message):
    await _handle(message, "bot")


# User client: works when only your user account has joined the source chat.
if user is not None:

    @user.on_message((filters.group | filters.channel), group=1)
    async def user_file_copier(client, message):
        await _handle(message, "user")


async def _warm_user_cache():
    """Load the user's chats once after startup so channel updates are delivered."""
    if user is None:
        return
    for _ in range(12):
        await asyncio.sleep(10)
        try:
            if user.is_connected:
                n = 0
                async for _d in user.get_dialogs():
                    n += 1
                LOGGER.info("User session ready: %s chats loaded", n)
                return
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
        except Exception as e:
            LOGGER.warning("User cache warm-up failed: %s", e)


async def _fallback_send(message, chat_id):
    """Used if a normal copy fails (for example, protected content)."""
    try:
        if not message.media:
            return False
        media = getattr(message, message.media.value, None)
        if media is None:
            return False
        caption = message.caption.html if message.caption else ""
        await message._client.send_cached_media(
            chat_id=chat_id, file_id=media.file_id, caption=caption
        )
        return True
    except Exception as e:
        LOGGER.error(
            "Fallback send failed for %s/%s: %s", message.chat.id, message.id, e
        )
        return False


async def copy_message(message, chat_id):
    mess = message
    mess.link_preview_options = LinkPreviewOptions(is_disabled=True)
    src = message.chat.id
    try:
        await mess.copy(chat_id)
        _record(src, chat_id, True)
    except FloodWait as e:
        await asyncio.sleep(e.value + 1)
        await copy_message(message, chat_id)
        return
    except Exception as e:
        LOGGER.error("Copy failed for %s/%s: %s", message.chat.id, message.id, e)
        ok = await _fallback_send(message, chat_id)
        _record(src, chat_id, ok)
    await asyncio.sleep(1)


loop = asyncio.get_event_loop()
loop.create_task(get_source())
loop.create_task(_warm_user_cache())