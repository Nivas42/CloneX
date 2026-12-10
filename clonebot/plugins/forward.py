# Copyright (C) 2024 @jithumon
#
# This is Forward.py (pro UI edition)
#
# This file is part of clonebot.

import asyncio
import time
from collections import deque
from sqlite3 import OperationalError

from pyrogram import filters
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton as Btn
from pyrogram.types import InlineKeyboardMarkup as Kb
from pyrogram.types import LinkPreviewOptions

from __main__ import bot, user
from clonebot import ADMINS, LOGGER
from clonebot.db.forward_sql import (
    get_dest_by_source,
    get_source_channels,
    init_database,
)
from clonebot.utils import ui

SOURCE_CHATS = []

# Live statistics (in memory, reset on restart or with the Reset button)
STATS = {"ok": 0, "failed": 0, "last": None, "start": time.time()}
PAIR_COUNTS = {}

# Never copy the same post twice (bot and user session may both see a chat)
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


def _record(src, dst, ok):
    if ok:
        STATS["ok"] += 1
        PAIR_COUNTS[(src, dst)] = PAIR_COUNTS.get((src, dst), 0) + 1
        STATS["last"] = ui.now_ist("%I:%M:%S %p - %d %b %Y")
    else:
        STATS["failed"] += 1


# ---------------------------------------------------------------------------
# Status panel
# ---------------------------------------------------------------------------
async def _view():
    up = time.time() - STATS["start"]
    rate = STATS["ok"] / up * 3600 if up > 0 else 0
    lines = [
        "📡 **Live Forward**",
        ui.LINE,
        f"🟢 Watching `{len(SOURCE_CHATS)}` source chat(s)",
        ui.row("⏱", "Uptime", ui.fmt_time(up)),
        "",
        ui.row("✅", "Forwarded", ui.num(STATS["ok"])),
        ui.row("❌", "Failed", ui.num(STATS["failed"])),
        ui.row("⚡", "Rate", f"{rate:.1f} / hour"),
        ui.row("🕒", "Last", STATS["last"] or "nothing yet"),
    ]
    if PAIR_COUNTS:
        top = sorted(PAIR_COUNTS.items(), key=lambda kv: -kv[1])[:8]
        names = await asyncio.gather(
            *[
                asyncio.gather(ui.chat_title(s, user, bot), ui.chat_title(d, user, bot))
                for (s, d), _ in top
            ]
        )
        lines += ["", "🔗 **Top routes**"]
        for ((s, d), n), (st, dt) in zip(top, names):
            lines.append(f"`{ui.clean(st)}` ➜ `{ui.clean(dt)}` · `{ui.num(n)}`")
    lines += ["", f"🕒 Updated `{ui.now_ist()}`"]
    kb = Kb(
        [
            [Btn("🔄 Refresh", callback_data="fwd_refresh"), Btn("🧹 Reset stats", callback_data="fwd_reset")],
            [Btn("🔗 Chat Pairs", callback_data="chats_open"), Btn("🏠 Menu", callback_data="start_cb")],
        ]
    )
    return "\n".join(lines), kb


@bot.on_message(filters.command("fwdstatus") & filters.user(ADMINS))
async def fwd_status(bot, message):
    text, kb = await _view()
    await message.reply_text(text, quote=True, reply_markup=ui.with_close(kb))


@bot.on_callback_query(filters.regex("^fwd_(open|refresh)$") & filters.user(ADMINS))
async def fwd_open(bot, query):
    await query.answer("Updated")
    text, kb = await _view()
    await ui.safe_edit(query.message, text, kb)


@bot.on_callback_query(filters.regex("^fwd_reset$") & filters.user(ADMINS))
async def fwd_reset(bot, query):
    STATS.update({"ok": 0, "failed": 0, "last": None, "start": time.time()})
    PAIR_COUNTS.clear()
    await query.answer("Stats reset")
    text, kb = await _view()
    await ui.safe_edit(query.message, text, kb)


# ---------------------------------------------------------------------------
# Source list refresh
# ---------------------------------------------------------------------------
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


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
async def _handle(message, via):
    curr_chat = message.chat.id
    if curr_chat not in SOURCE_CHATS:
        return
    LOGGER.info("Source post: chat=%s msg=%s via=%s", curr_chat, message.id, via)
    if _already_handled(curr_chat, message.id):
        return
    for chat in await get_dest_by_source(curr_chat):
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
    """Load the user's chats once so channel updates are delivered."""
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
    """Used when a normal copy fails (for example, protected content)."""
    try:
        if not message.media:
            return False
        media = getattr(message, message.media.value, None)
        if media is None:
            return False
        caption = message.caption.html if message.caption else ""
        await message._client.send_cached_media(chat_id=chat_id, file_id=media.file_id, caption=caption)
        return True
    except Exception as e:
        LOGGER.error("Fallback send failed for %s/%s: %s", message.chat.id, message.id, e)
        return False


async def copy_message(message, chat_id, attempts=5):
    message.link_preview_options = LinkPreviewOptions(is_disabled=True)
    src = message.chat.id
    for _ in range(attempts):
        try:
            await message.copy(chat_id)
            _record(src, chat_id, True)
            break
        except FloodWait as e:
            LOGGER.warning("FloodWait %ss while forwarding", e.value)
            await asyncio.sleep(e.value + 1)
        except Exception as e:
            LOGGER.error("Copy failed for %s/%s: %s", src, message.id, e)
            _record(src, chat_id, await _fallback_send(message, chat_id))
            break
    else:
        _record(src, chat_id, False)
    await asyncio.sleep(1)


loop = asyncio.get_event_loop()
loop.create_task(get_source())
loop.create_task(_warm_user_cache())
