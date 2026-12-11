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
from pyrogram.enums import ParseMode
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton as Btn
from pyrogram.types import InlineKeyboardMarkup as Kb
from pyrogram.types import (
    InputMediaAudio,
    InputMediaDocument,
    InputMediaPhoto,
    InputMediaVideo,
    LinkPreviewOptions,
)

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


def _record(src, dst, ok, n=1):
    if ok:
        STATS["ok"] += n
        PAIR_COUNTS[(src, dst)] = PAIR_COUNTS.get((src, dst), 0) + n
        STATS["last"] = ui.now_ist("%I:%M:%S %p - %d %b %Y")
    else:
        STATS["failed"] += n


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
    if message.media_group_id:  # part of an album: collect it, send as ONE album
        _collect_album(message)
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
        await message._client.send_cached_media(
            chat_id=chat_id, file_id=media.file_id, caption=caption, parse_mode=ParseMode.HTML
        )
        return True
    except Exception as e:
        LOGGER.error("Fallback send failed for %s/%s: %s", message.chat.id, message.id, e)
        return False


# ---------------------------------------------------------------------------
# Albums ("bundles"): Telegram delivers each file as its own update, so we wait
# until no new part arrived for ALBUM_WAIT seconds, then send them together.
# ---------------------------------------------------------------------------
ALBUM_WAIT = 2.5
_ALBUMS = {}  # (chat_id, media_group_id) -> {"client", "msgs", "last"}
_ALBUM_TASKS = set()


def _collect_album(message):
    key = (message.chat.id, message.media_group_id)
    bucket = _ALBUMS.get(key)
    if bucket is None:
        bucket = _ALBUMS[key] = {"client": message._client, "msgs": {}, "last": 0.0}
        task = asyncio.create_task(_flush_album(key))
        _ALBUM_TASKS.add(task)
        task.add_done_callback(_ALBUM_TASKS.discard)
    bucket["msgs"][message.id] = message
    bucket["last"] = time.monotonic()


def _input_media(msg):
    """Build the album item for one source message (None if not album-able)."""
    if not msg.media:
        return None
    kind = msg.media.value
    media = getattr(msg, kind, None)
    if media is None or not hasattr(media, "file_id"):
        return None
    caption = msg.caption.html if msg.caption else ""
    cls = {
        "photo": InputMediaPhoto,
        "video": InputMediaVideo,
        "audio": InputMediaAudio,
        "document": InputMediaDocument,
    }.get(kind)
    # HTML explicitly: the default parser would eat characters like __ -- ~~ in names
    return cls(media.file_id, caption=caption, parse_mode=ParseMode.HTML) if cls else None


async def _flush_album(key):
    while True:
        bucket = _ALBUMS.get(key)
        wait = bucket["last"] + ALBUM_WAIT - time.monotonic()
        if wait <= 0:
            break
        await asyncio.sleep(wait)
    bucket = _ALBUMS.pop(key)
    client, src = bucket["client"], key[0]
    msgs = sorted(bucket["msgs"].values(), key=lambda m: m.id)
    try:  # ask Telegram for the complete album (in case a part was missed)
        full = await client.get_media_group(src, msgs[0].id)
        if len(full) >= len(msgs):
            msgs = sorted(full, key=lambda m: m.id)
    except Exception as e:
        LOGGER.warning("Could not load full album %s/%s: %s", src, key[1], e)
    LOGGER.info("Forwarding album of %s file(s) from %s", len(msgs), src)
    for chat in await get_dest_by_source(src):
        await copy_album(client, msgs, src, chat)


async def copy_album(client, msgs, src, chat_id, attempts=5):
    media = [m for m in (_input_media(x) for x in msgs) if m is not None]
    n = len(msgs)
    # 1) send as a new album, 2) copy the album, 3) copy files one by one
    senders = []
    if media and len(media) == n:
        senders.append(lambda: client.send_media_group(chat_id, media))
    senders.append(lambda: client.copy_media_group(chat_id, src, msgs[0].id))
    for send in senders:
        for _ in range(attempts):
            try:
                await send()
                _record(src, chat_id, True, n)
                await asyncio.sleep(1)
                return
            except FloodWait as e:
                LOGGER.warning("FloodWait %ss while sending album", e.value)
                await asyncio.sleep(e.value + 1)
            except Exception as e:
                LOGGER.error("Album send failed for %s -> %s: %s", src, chat_id, e)
                break
    for m in msgs:  # last resort: still deliver every file
        await copy_message(m, chat_id)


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
