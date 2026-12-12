# Copyright (C) 2024 @jithumon
#
# This is Clone.py (pro UI edition)
#
# This file is part of clonebot.

import asyncio
import html
import random
import re
import time

from pyrogram import filters
from pyrogram.enums import ParseMode
from pyrogram.errors import (
    ChannelInvalid,
    ChannelPrivate,
    FileReferenceEmpty,
    FileReferenceExpired,
    FloodWait,
    MediaCaptionTooLong,
    MediaEmpty,
    PeerIdInvalid,
    UserNotParticipant,
)
from pyrogram.types import InlineKeyboardButton as Btn
from pyrogram.types import InlineKeyboardMarkup as Kb

from __main__ import bot, user
from clonebot import ADMINS, LOGGER
from clonebot.db.clone_sql import (
    clear_channels,
    count_documents,
    delete_data,
    delete_files,
    get_channel_by_number,
    get_channels,
    get_custom_caption,
    get_search_results,
    save_channels,
    update_channel_progress,
)
from clonebot.utils import store, ui
from clonebot.utils.control import INDEX, TASK, get_profile, get_profile_name

FILES_PER_CHANNEL = 980_000
MEDIA_TYPES = ("document", "photo", "video", "audio")
ACCESS_ERRORS = (ChannelInvalid, PeerIdInvalid, ChannelPrivate, UserNotParticipant)
MAX_FILE_RETRIES = 3  # a failing file is retried this many times, then reported
PROGRESS_EVERY = 8  # seconds between progress edits (Telegram edit limits)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
class _Halt(Exception):
    """Stops the clone loop cleanly. outcome: stopped | access | error"""

    def __init__(self, outcome, detail=""):
        super().__init__(detail)
        self.outcome = outcome
        self.detail = detail


def _rnd(rng):
    lo, hi = rng
    if isinstance(lo, float) or isinstance(hi, float):
        return random.uniform(lo, hi)
    return random.randint(lo, hi)


def _to_int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return x


class Pacer:
    """Anti-ban rests for the user session (replaces four nested counters)."""

    ORDER = ("m", "a", "b", "c")
    REASONS = {"m": "Long rest", "a": "Rest", "b": "Short rest", "c": "Breather"}

    def __init__(self):
        self.left = {k: _rnd(get_profile()[k]) for k in self.ORDER}

    def tick(self):
        for k in self.left:
            self.left[k] -= 1

    def due(self):
        for k in self.ORDER:
            if self.left[k] <= 0:
                return k
        return None

    def pause_seconds(self, k):
        return _rnd(get_profile()[k + "_pause"])

    def reset(self, k):
        self.left[k] = _rnd(get_profile()[k])


def fit_caption(caption, limit=1024):
    if not caption or len(caption) <= limit:
        return caption
    LOGGER.info("Caption trimmed from %s to %s characters", len(caption), limit)
    return caption[: limit - 1].rstrip() + "…"


async def get_caption(original_caption, file_name, file_id):
    """Returns (caption, parse_mode).

    * Original captions are sent EXACTLY as stored (parsing disabled). With the
      default parser, characters such as __ -- ~~ || ` <..> are treated as
      formatting marks and silently removed, which cut file names short.
    * A custom caption is HTML (set from your own formatted message); the file
      name is escaped before it is inserted.
    """
    custom = await get_custom_caption()
    # Photos (and unnamed media) are stored with the file_id as their "name".
    # Never publish that: keep the original caption for such files instead.
    unnamed = re.sub(r"_group_\d+$", "", file_name or "") == file_id
    if custom and not (unnamed and "{file_name}" in custom):
        clean_name = re.sub(r"_group_\d+$", "", file_name or "")  # album marker added by /index
        return custom.replace("{file_name}", html.escape(clean_name)), ParseMode.HTML
    return original_caption, ParseMode.DISABLED


async def _caption_limit():
    if user is None:
        return 1024
    try:
        me = await user.get_me()
        return 2048 if getattr(me, "is_premium", False) else 1024
    except Exception as e:
        LOGGER.warning("Could not check Premium status: %s", e)
        return 1024


async def _with_flood(fn, tries=10):
    """Run fn(); on FloodWait sleep and retry instead of dropping the file."""
    for attempt in range(1, tries + 1):
        try:
            return await fn()
        except FloodWait as e:
            LOGGER.warning("FloodWait %ss (attempt %s/%s)", e.value, attempt, tries)
            await asyncio.sleep(e.value + 1)
    return await fn()


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------
async def _send_original(client, chat_id, it):
    """Send the media with the source post's caption and formatting, unchanged.

    Returns False if that is not possible, so the caller can use the stored data.
    """
    msg = await _with_flood(
        lambda: client.get_messages(_to_int(it.from_channel), int(it.message_id))
    )
    media = getattr(msg, it.file_type, None)
    if media is None:
        return False
    try:
        await _with_flood(
            lambda: client.send_cached_media(
                chat_id=chat_id,
                file_id=media.file_id,
                caption=msg.caption or "",
                parse_mode=ParseMode.DISABLED,  # no entities: keep the text literally
                caption_entities=msg.caption_entities,
                show_caption_above_media=getattr(msg, "show_caption_above_media", None),
            )
        )
    except MediaCaptionTooLong:
        return False
    return True


async def _send_bot(chat_id, it, caption, mode):
    try:
        if it.file_type in MEDIA_TYPES:
            if mode == ParseMode.DISABLED and await _send_original(bot, chat_id, it):
                return True
            try:
                await _with_flood(
                    lambda: bot.send_cached_media(
                        chat_id=chat_id, file_id=it.file_id, caption=caption, parse_mode=mode
                    )
                )
                return True
            except (FileReferenceExpired, FileReferenceEmpty, MediaEmpty, ValueError) as e:
                LOGGER.error("Invalid file_id %s: %s (falling back to copy)", it.file_id, e)
        await _with_flood(
            lambda: bot.copy_message(
                chat_id=chat_id,
                from_chat_id=_to_int(it.from_channel),
                message_id=int(it.message_id),
                caption=None if mode == ParseMode.DISABLED else caption,
                parse_mode=None if mode == ParseMode.DISABLED else mode,
            )
        )
        return True
    except ACCESS_ERRORS:
        raise
    except Exception as e:
        LOGGER.error("Bot send failed for %s: %s", it.message_id, e)
        return False


async def _refetch_and_send(chat_id, it, caption, mode):
    msg = await user.get_messages(_to_int(it.from_channel), int(it.message_id))
    for kind in MEDIA_TYPES:
        media = getattr(msg, kind, None)
        if media is not None:
            await _with_flood(
                lambda: user.send_cached_media(
                    chat_id=chat_id, file_id=media.file_id, caption=caption, parse_mode=mode
                )
            )
            return True
    LOGGER.error("Message %s has no media any more (deleted at source?)", it.message_id)
    return False


async def _send_user(chat_id, it, caption, mode):
    try:
        if it.file_type in MEDIA_TYPES:
            if mode == ParseMode.DISABLED and await _send_original(user, chat_id, it):
                return True
            try:
                await _with_flood(
                    lambda: user.send_cached_media(
                        chat_id=chat_id, file_id=it.file_id, caption=caption, parse_mode=mode
                    )
                )
                return True
            except (FileReferenceExpired, FileReferenceEmpty, MediaEmpty):
                return await _refetch_and_send(chat_id, it, caption, mode)
        await _with_flood(
            lambda: user.copy_message(
                chat_id=chat_id,
                from_chat_id=_to_int(it.from_channel),
                message_id=int(it.message_id),
                caption=None if mode == ParseMode.DISABLED else caption,
                parse_mode=None if mode == ParseMode.DISABLED else mode,
            )
        )
        return True
    except ACCESS_ERRORS:
        raise
    except Exception as e:
        LOGGER.error("User send failed for %s: %s", it.message_id, e)
        return False


# ---------------------------------------------------------------------------
# Destination channels
# ---------------------------------------------------------------------------
async def _destination(overall):
    row = await get_channel_by_number(overall // FILES_PER_CHANNEL + 1)
    if row is None:
        rows = await get_channels()
        if not rows:
            raise _Halt("error", "No destination channels saved. Use /clone again.")
        row = rows[0]
    try:
        return int(row.channel_id), row
    except (TypeError, ValueError):
        raise _Halt("error", f"Invalid channel ID: {row.channel_id}")


# ---------------------------------------------------------------------------
# The clone loop
# ---------------------------------------------------------------------------
async def run_clone(panel_msg, resume_count=0):
    t = TASK  # whoever launches this coroutine calls TASK.start() first
    panel = ui.Panel(panel_msg, interval=PROGRESS_EVERY)
    t.panel = panel
    pacer = Pacer()
    caption_limit = await _caption_limit()
    fail_counts, failed_ids, announced = {}, [], set()
    outcome, detail = "done", ""

    async def render(force=False):
        await panel.show(ui.clone_card(t, get_profile_name()), ui.task_kb(t), force=force)

    async def nap(kind):
        secs = pacer.pause_seconds(kind)
        t.sleep_reason = Pacer.REASONS[kind]
        t.wake_at = time.time() + secs
        t.mark("sleeping")
        LOGGER.info("%s: sleeping %ss after %s files", t.sleep_reason, int(secs), t.overall)
        while not t.stop_requested and t.wake_at - time.time() > 0:
            await render()
            await t.sleep(min(t.wake_at - time.time(), PROGRESS_EVERY))
        t.mark("running")
        pacer.reset(kind)
        if t.stop_requested:
            raise _Halt("stopped")

    try:
        await render(force=True)
        while await count_documents() != 0:
            batch = list(await get_search_results())
            if not batch:
                break
            for it in batch:
                await t.checkpoint()
                if t.stop_requested:
                    raise _Halt("stopped")

                dst, ch = await _destination(t.overall)
                t.channel_label = f"{ch.channel_number} · {ch.channel_id}"
                if t.overall and t.overall % FILES_PER_CHANNEL == 0 and ch.channel_number not in announced:
                    announced.add(ch.channel_number)
                    await bot.send_message(
                        panel_msg.chat.id,
                        f"🔀 Reached `{num_fmt(t.overall)}` files. Switching to channel "
                        f"`{ch.channel_number}` (`{ch.channel_id}`).",
                    )

                is_user = it.worker != "bot"
                if is_user and user is None:
                    raise _Halt("error", "User session is not configured.")

                caption, mode = await get_caption(it.caption, it.file_name, it.file_id)
                caption = fit_caption(caption, caption_limit if is_user else 1024)

                if is_user:
                    due = pacer.due()
                    if due:
                        await nap(due)

                try:
                    ok = await (_send_user if is_user else _send_bot)(dst, it, caption, mode)
                except ACCESS_ERRORS as e:
                    raise _Halt("access", f"{type(e).__name__} while sending to {dst}")

                if not ok:
                    key = (it.file_id, it.message_id)
                    fail_counts[key] = fail_counts.get(key, 0) + 1
                    if fail_counts[key] < MAX_FILE_RETRIES:
                        LOGGER.warning(
                            "Message %s failed (attempt %s/%s), will retry",
                            it.message_id, fail_counts[key], MAX_FILE_RETRIES,
                        )
                        if await t.sleep(3):
                            raise _Halt("stopped")
                        continue
                    failed_ids.append(it.message_id)
                    t.failed += 1
                    LOGGER.error("Giving up on message %s", it.message_id)
                else:
                    t.last_ok = ui.now_ist()
                    LOGGER.info("Cloned %s | %s | %s", it.message_id, it.file_type, it.file_name)

                await delete_data(it.file_id, it.from_channel, it.message_id)
                t.processed += 1
                done_ch = await get_channel_by_number((t.overall - 1) // FILES_PER_CHANNEL + 1)
                if done_ch:
                    await update_channel_progress(done_ch.channel_id, 1)

                if is_user:
                    pacer.tick()
                    gap = round(_rnd(get_profile()["per_file"]), 1)
                else:
                    gap = 1
                await render()
                if await t.sleep(gap):
                    raise _Halt("stopped")
    except _Halt as h:
        outcome, detail = h.outcome, h.detail
    except Exception as e:
        LOGGER.exception("Clone crashed")
        outcome, detail = "error", f"{type(e).__name__}: {e}"
    finally:
        per_channel = []
        try:
            rows = await get_channels() or []
            per_channel = [(c.channel_number, c.channel_id, c.processed_files) for c in rows]
            if outcome == "done":
                await clear_channels()
                LOGGER.info("Clone complete, channels cleared from database")
        except Exception as e:
            LOGGER.error("Final DB step failed: %s", e)
        await panel.show(
            ui.clone_final_card(outcome, t, detail, per_channel),
            ui.clone_final_kb(outcome),
            force=True,
        )
        if failed_ids:
            ids = ", ".join(str(i) for i in failed_ids[:100])
            try:
                await bot.send_message(
                    panel_msg.chat.id,
                    f"⚠️ **{len(failed_ids)} file(s) could not be cloned.**\n"
                    f"Source message IDs:\n`{ids}`",
                )
            except Exception as e:
                LOGGER.error(e)
        t.finish()


def num_fmt(n):
    return ui.num(n)


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
def _dest_label():
    ids = store.get_destinations()
    if not ids:
        return "not set"
    return ids[0] + (f" (+{len(ids) - 1} more)" if len(ids) > 1 else "")


async def _dashboard():
    if TASK.running:
        return ui.clone_card(TASK, get_profile_name()), ui.task_kb(TASK)

    total = await count_documents()
    channels = await get_channels() or []
    pending = sum(c.pending_files for c in channels)
    processed = sum(c.processed_files for c in channels)
    lines = [
        "🚀 **Clone Center**",
        ui.LINE,
        f"📌 State: {ui.BADGES[TASK.state]}",
        ui.row("📦", "Files in database", ui.num(total)),
        ui.row("🎚", "Speed profile", get_profile_name()),
        ui.row("🎯", "Default destination", _dest_label()),
    ]
    if channels:
        lines += ["", f"📡 **Saved channels** · done `{ui.num(processed)}` · pending `{ui.num(pending)}`"]
        for c in channels[:6]:
            lines.append(
                f"`#{c.channel_number}` `{c.channel_id}` · "
                f"`{ui.num(c.processed_files)}` done / `{ui.num(c.pending_files)}` left"
            )
    rows = []
    if pending > 0:
        rows.append([Btn("▶️ Resume", callback_data="clone_resume"), Btn("🗑 Clear DB", callback_data="db_clear_ask")])
    elif total > 0:
        rows.append([Btn("🚀 Start Clone", callback_data="clone_new"), Btn("🗑 Clear DB", callback_data="db_clear_ask")])
    else:
        lines += ["", "📭 Nothing indexed yet. Index a channel first."]
        rows.append([Btn("🔍 Index Channel", callback_data="idx_start")])
    rows.append([Btn("🔄 Refresh", callback_data="clone_open"), Btn("🏠 Menu", callback_data="start_cb")])
    return "\n".join(lines), Kb(rows)


@bot.on_message(filters.command(["status", "channels"]) & filters.user(ADMINS))
async def status_cmd(bot, message):
    """Shows what the bot is doing. Live panels jump to the bottom of the chat."""
    chat_id = message.chat.id
    await ui.delete_quiet(message)  # keep the chat clean
    busy = False
    if INDEX.running:
        busy = True
        await ui.relocate(INDEX.panel, bot, chat_id, ui.index_card_live(INDEX), ui.index_kb())
    if TASK.running:
        busy = True
        await ui.relocate(
            TASK.panel, bot, chat_id, ui.clone_card(TASK, get_profile_name()), ui.task_kb(TASK)
        )
    if not busy:  # idle: show the overview and remove it after 5 minutes
        text, kb = await _dashboard()
        msg = await bot.send_message(
            chat_id,
            text + "\n\n⏳ This message disappears in 5 minutes.",
            reply_markup=ui.with_close(kb),
            link_preview_options=ui.NO_PREVIEW,
        )
        ui.schedule_delete(msg, 300)


@bot.on_callback_query(filters.regex("^clone_open$") & filters.user(ADMINS))
async def clone_open(bot, query):
    await query.answer()
    text, kb = await _dashboard()
    await ui.safe_edit(query.message, text, kb)


@bot.on_message(filters.command("total") & filters.user(ADMINS))
async def total_cmd(bot, message):
    chat_id = message.chat.id
    await ui.delete_quiet(message)
    try:
        await ui.notice(bot, chat_id, f"📦 Files in database: `{ui.num(await count_documents())}`", 30)
    except Exception as e:
        LOGGER.error(e)
        await ui.notice(bot, chat_id, f"❌ Error: `{e}`", 30)


# ---------------------------------------------------------------------------
# Start / resume flow
# ---------------------------------------------------------------------------
async def start_clone_flow(chat_id, user_id):
    """Uses the saved default destination; only asks if none (or too few) are saved."""
    if TASK.running:
        await ui.notice(bot, chat_id, "⚠️ A clone task is already running. Send /status to see it.")
        return

    channels = await get_channels() or []
    if sum(c.pending_files for c in channels) > 0:
        text, kb = await _dashboard()
        await ui.notice(bot, chat_id, "⚠️ **An unfinished task exists.**\n\n" + text, 120, kb)
        return
    if channels:
        await clear_channels()

    total = await count_documents()
    if total == 0:
        await ui.notice(
            bot, chat_id, "📭 **Nothing to clone.** The database is empty.", 60,
            Kb([[Btn("🔍 Index Channel", callback_data="idx_start")]]),
        )
        return

    needed = -(-total // FILES_PER_CHANNEL)
    ids = store.get_destinations()[:needed]
    asked = False
    for i in range(len(ids) + 1, needed + 1):
        nxt = await ui.ask_int(
            bot, chat_id, user_id,
            f"🎯 **Destination channel {i} of {needed}**\n\n"
            f"📦 Files indexed: `{ui.num(total)}`\n"
            "Send the destination channel ID (`-100…`).\n"
            "It is saved as your default, so you won't be asked again. "
            "Change it anytime with /setdest.",
            prefix="-100",
        )
        if nxt is None:
            return
        ids.append(nxt)
        asked = True
    if asked:
        store.set_destinations(ids)

    data = []
    for i, cid in enumerate(ids, 1):
        pend = min(FILES_PER_CHANNEL, total - (i - 1) * FILES_PER_CHANNEL)
        if pend > 0:
            data.append(
                {"channel_id": cid, "channel_number": i, "pending_files": pend,
                 "processed_files": 0, "status": "pending"}
            )
    await clear_channels()
    await save_channels(data)
    LOGGER.info("Saved %s destination channel(s)", len(data))

    TASK.start(total=total, base=0)  # claim the slot before any await
    try:
        msg = await bot.send_message(chat_id, "🚀 Starting clone…", link_preview_options=ui.NO_PREVIEW)
    except Exception:
        TASK.finish()
        raise
    TASK.task = asyncio.create_task(run_clone(msg))


@bot.on_message(filters.command("clone") & filters.user(ADMINS))
async def clone_cmd(bot, message):
    chat_id, user_id = message.chat.id, message.from_user.id
    await ui.delete_quiet(message)  # keep the chat clean
    await start_clone_flow(chat_id, user_id)


@bot.on_callback_query(filters.regex("^clone_new$") & filters.user(ADMINS))
async def clone_new(bot, query):
    await query.answer()
    chat_id = query.message.chat.id
    await ui.delete_quiet(query.message)  # the old card goes away, the clone card appears
    await start_clone_flow(chat_id, query.from_user.id)


@bot.on_message(filters.command("reclone") & filters.user(ADMINS))
async def reclone_cmd(bot, message):
    channels = await get_channels() or []
    if not channels or await count_documents() == 0:
        await message.reply_text("❌ Nothing to resume. Use /clone to start a new task.", quote=True)
        return
    text, kb = await _dashboard()
    await message.reply_text(text, quote=True, reply_markup=ui.with_close(kb))


@bot.on_callback_query(filters.regex("^clone_(go|resume)$") & filters.user(ADMINS))
async def clone_go(bot, query):
    if TASK.running:
        await query.answer("A task is already running.", show_alert=True)
        return
    channels = await get_channels() or []
    if not channels or await count_documents() == 0:
        await query.answer("Nothing to run. Use /clone first.", show_alert=True)
        return
    resumed = sum(c.processed_files for c in channels)
    await query.answer("Starting…")
    chat_id = query.message.chat.id
    TASK.start(total=await count_documents(), base=resumed)  # claim the slot first
    await ui.delete_quiet(query.message)  # may be a self-deleting /status message
    try:
        msg = await bot.send_message(chat_id, "▶️ Resuming clone…", link_preview_options=ui.NO_PREVIEW)
    except Exception:
        TASK.finish()
        raise
    # Runs in the background so the button press returns immediately.
    TASK.task = asyncio.create_task(run_clone(msg))


@bot.on_callback_query(filters.regex("^clone_cancel$") & filters.user(ADMINS))
async def clone_cancel(bot, query):
    await query.answer("Cancelled")
    await clear_channels()
    await ui.safe_edit(query.message, "🚫 Clone cancelled.", ui.back_kb())


# ---------------------------------------------------------------------------
# Pause / Resume / Stop buttons
# ---------------------------------------------------------------------------
@bot.on_callback_query(filters.regex("^ct_(pause|resume|stop|refresh)$") & filters.user(ADMINS))
async def task_controls(bot, query):
    if not TASK.running:
        await query.answer("No task is running.", show_alert=True)
        text, kb = await _dashboard()
        await ui.safe_edit(query.message, text, kb)
        return
    act = query.data[3:]
    if act == "pause":
        TASK.pause()
        await query.answer("Paused after the current file.")
    elif act == "resume":
        TASK.resume()
        await query.answer("Resumed.")
    elif act == "stop":
        TASK.stop()
        await query.answer("Stopping… progress is saved.")
    else:
        await query.answer("Updated")
    await ui.safe_edit(query.message, ui.clone_card(TASK, get_profile_name()), ui.task_kb(TASK))


# ---------------------------------------------------------------------------
# Clear database (with confirmation)
# ---------------------------------------------------------------------------
async def _ask_clear(chat_msg=None, message=None):
    text = (
        "⚠️ **Clear the database?**\n\nThis removes every indexed file and the saved "
        "channel plan. It cannot be undone."
    )
    kb = Kb([[Btn("✅ Yes, clear", callback_data="db_clear_yes"), Btn("❌ No", callback_data="clone_open")]])
    return text, kb


@bot.on_message(filters.command("cleardb") & filters.user(ADMINS))
async def cleardb_cmd(bot, message):
    if TASK.running:
        await message.reply_text("⚠️ Stop the running task first.", quote=True)
        return
    text, kb = await _ask_clear()
    await message.reply_text(text, quote=True, reply_markup=ui.with_close(kb))


@bot.on_callback_query(filters.regex("^db_clear_ask$") & filters.user(ADMINS))
async def cleardb_ask(bot, query):
    await query.answer()
    if TASK.running:
        await query.answer("Stop the running task first.", show_alert=True)
        return
    text, kb = await _ask_clear()
    await ui.safe_edit(query.message, text, kb)


@bot.on_callback_query(filters.regex("^db_clear_yes$") & filters.user(ADMINS))
async def cleardb_yes(bot, query):
    if TASK.running:
        await query.answer("Stop the running task first.", show_alert=True)
        return
    await query.answer("Clearing…")
    try:
        files_ok = await delete_files()
        chans_ok = await clear_channels()
        text = "✅ Database cleared." if (files_ok and chans_ok) else "⚠️ Cleared with warnings. Check /logs."
        LOGGER.info("Database cleared (files=%s channels=%s)", files_ok, chans_ok)
    except Exception as e:
        LOGGER.error(e)
        text = f"❌ Error: `{e}`"
    await ui.safe_edit(query.message, text, ui.back_kb())
