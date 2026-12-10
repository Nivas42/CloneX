# Copyright (C) 2024 @jithumon
#
# This is Index.py (pro UI edition)
#
# This file is part of clonebot.

import asyncio
import time
from typing import AsyncGenerator, Union

from pyrogram import filters, types
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import FloodWait
from pyrogram.types import InlineKeyboardButton as Btn
from pyrogram.types import InlineKeyboardMarkup as Kb

from __main__ import bot, user
from clonebot import ADMINS, LOGGER, SESSION
from clonebot.db.clone_sql import save_data_batch
from clonebot.utils import ui
from clonebot.utils.control import INDEX
from clonebot.utils.file_support import unpack_new_file_id

lock = asyncio.Lock()
PROGRESS_EVERY = 8
BATCH_SIZE = 100

# False = every file of an album keeps its own caption (recommended).
# True  = the captions of the whole album are merged onto its first file.
MERGE_ALBUM_CAPTIONS = False

CATEGORIES = {
    "empty": "All messages",
    "docvid": "Documents & videos",
    "document": "Documents",
    "photo": "Photos",
    "video": "Videos",
    "audio": "Audio",
}


# ---------------------------------------------------------------------------
# Step 1: choose channel
# ---------------------------------------------------------------------------
async def _detect_worker(channel_id):
    """Bot if it is admin there, else the user session if it is a member."""
    try:
        m = await bot.get_chat_member(channel_id, "me")
        if m.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER):
            return "bot"
    except Exception:
        pass
    if SESSION and user is not None:
        try:
            m = await user.get_chat_member(channel_id, "me")
            if m.status in (
                ChatMemberStatus.ADMINISTRATOR,
                ChatMemberStatus.OWNER,
                ChatMemberStatus.MEMBER,
            ):
                return "user"
        except Exception:
            pass
    return None


async def index_flow(chat_id, user_id):
    if lock.locked() or INDEX.running:
        await ui.notice(bot, chat_id, "⏳ An indexing job is already running. Send /status to see it.")
        return
    cid = await ui.ask_int(
        bot, chat_id, user_id,
        "🔍 **Index a channel**\nSend the channel ID (`-100…`).",
        prefix="-100",
    )
    if cid is None:
        return
    status = await bot.send_message(chat_id, "🔎 Checking access…")
    worker = await _detect_worker(int(cid))
    if worker is None:
        await ui.safe_edit(
            status,
            "🚫 **Cannot access this chat.**\n\nMake the bot an admin there, or join it with "
            "your user session and set `SESSION`.",
            ui.back_kb(),
        )
        return
    title = await ui.chat_title(int(cid), bot if worker == "bot" else user)
    mode = (
        "**Bot** · fast cloning"
        if worker == "bot"
        else "**User session** · cloning is slower, with anti-ban rests"
    )
    await ui.safe_edit(
        status,
        f"✅ **Access OK**\n{ui.LINE}\n📡 Chat: `{ui.clean(title)}`\n🛠 Worker: {mode}\n\n"
        "Where should indexing **start**?",
        Kb(
            [
                [
                    Btn("⏮ From beginning", callback_data=f"frm_1_{worker}_{cid}"),
                    Btn("🔢 From message ID", callback_data=f"frm_spc_{worker}_{cid}"),
                ]
            ]
        ),
    )


@bot.on_message(filters.private & filters.command("index") & filters.user(ADMINS))
async def index_cmd(bot, message):
    chat_id, user_id = message.chat.id, message.from_user.id
    await ui.delete_quiet(message)  # keep the chat clean
    await index_flow(chat_id, user_id)


@bot.on_callback_query(filters.regex("^idx_start$") & filters.user(ADMINS))
async def index_btn(bot, query):
    await query.answer()
    await index_flow(query.message.chat.id, query.from_user.id)


# ---------------------------------------------------------------------------
# Step 2: start id
# ---------------------------------------------------------------------------
def _end_kb(worker, cid, skip_no):
    rows = []
    if worker == "user":  # bots cannot read chat history, so only the user can find the end
        rows.append([Btn("⏭ Till the end", callback_data=f"till_0_{worker}_{cid}_{skip_no}")])
    rows.append([Btn("🔢 Till message ID", callback_data=f"till_spc_{worker}_{cid}_{skip_no}")])
    return Kb(rows)


@bot.on_callback_query(filters.regex("^frm_") & filters.user(ADMINS))
async def from_handler(bot, query):
    await query.answer()
    _, start, worker, cid = query.data.split("_", 3)
    chat_id = query.message.chat.id
    if start == "spc":
        text = await ui.ask_int(bot, chat_id, query.from_user.id, "🔢 Send the **message ID** to start from.")
        if text is None:
            return
        skip_no = max(int(text), 1)
        await query.message.delete()
        await bot.send_message(chat_id, "🎯 Where should indexing **end**?", reply_markup=ui.with_close(_end_kb(worker, cid, skip_no)))
    else:
        await ui.safe_edit(query.message, "🎯 Where should indexing **end**?", _end_kb(worker, cid, 1))


# ---------------------------------------------------------------------------
# Step 3: end id
# ---------------------------------------------------------------------------
async def _latest_id(chat_id):
    async for m in user.get_chat_history(chat_id, limit=1):
        return m.id
    return 0


@bot.on_callback_query(filters.regex("^till_") & filters.user(ADMINS))
async def till_handler(bot, query):
    await query.answer()
    _, end, worker, cid, skip_no = query.data.split("_", 4)
    chat_id, skip_no = query.message.chat.id, int(skip_no)

    if end == "spc":
        text = await ui.ask_int(bot, chat_id, query.from_user.id, "🔢 Send the **message ID** to stop at.")
        if text is None:
            return
        end_id = int(text)
        await query.message.delete()
        target = None
    else:
        try:
            end_id = await _latest_id(int(cid))
        except Exception as e:
            await ui.safe_edit(query.message, f"❌ Could not read the last message ID: `{e}`", ui.back_kb())
            return
        target = query.message

    if end_id < skip_no:
        await ui.notice(bot, chat_id, "❌ The end ID must be larger than the start ID.", 10)
        return

    rows = [[Btn("📚 All messages", callback_data=f"cat_empty_{worker}_{cid}_{skip_no}_{end_id}")]]
    rows.append([Btn("📄 Docs & videos", callback_data=f"cat_docvid_{worker}_{cid}_{skip_no}_{end_id}")])
    rows.append(
        [
            Btn("📁 Documents", callback_data=f"cat_document_{worker}_{cid}_{skip_no}_{end_id}"),
            Btn("🖼 Photos", callback_data=f"cat_photo_{worker}_{cid}_{skip_no}_{end_id}"),
        ]
    )
    rows.append(
        [
            Btn("🎬 Videos", callback_data=f"cat_video_{worker}_{cid}_{skip_no}_{end_id}"),
            Btn("🎵 Audio", callback_data=f"cat_audio_{worker}_{cid}_{skip_no}_{end_id}"),
        ]
    )
    text = (
        f"📦 Range: `{ui.num(skip_no)}` → `{ui.num(end_id)}` "
        f"(`{ui.num(end_id - skip_no + 1)}` messages)\n\nWhat should be indexed?"
    )
    if target:
        await ui.safe_edit(target, text, Kb(rows))
    else:
        await bot.send_message(chat_id, text, reply_markup=ui.with_close(Kb(rows)))


# ---------------------------------------------------------------------------
# Step 4: run
# ---------------------------------------------------------------------------
@bot.on_callback_query(filters.regex("^cat_") & filters.user(ADMINS))
async def category_handler(bot, query):
    _, cat, worker, cid, skip_no, end_id = query.data.split("_", 5)
    if lock.locked() or INDEX.running:
        await query.answer("An indexing job is already running.", show_alert=True)
        return
    await query.answer("Starting…")
    start, end = int(skip_no), int(end_id)
    title = await ui.chat_title(int(cid), bot if worker == "bot" else user)
    INDEX.start(total=end - start + 1, label=f"{title} · {CATEGORIES.get(cat, cat)}")  # claim first
    panel = ui.Panel(query.message, interval=PROGRESS_EVERY)
    INDEX.panel = panel
    await panel.show(ui.index_card_live(INDEX), ui.index_kb(), force=True)
    INDEX.task = asyncio.create_task(index_handler(panel, cid, worker, cat, start, end))


async def iter_messages(
    client, chat_id: Union[int, str], start: int, end: int, state: dict = None
) -> AsyncGenerator["types.Message", None]:
    """Yield messages with IDs start..end (inclusive), 200 per request.

    Transient errors are retried. If it still fails, the reason and the message
    ID are stored in `state` so the result card can say the scan stopped early.
    """
    cur, errors = max(start, 1), 0
    while cur <= end:
        ids = list(range(cur, min(cur + 200, end + 1)))
        try:
            messages = await client.get_messages(chat_id=chat_id, message_ids=ids)
        except FloodWait as e:
            LOGGER.warning("FloodWait %ss while indexing", e.value)
            await asyncio.sleep(e.value + 1)
            continue
        except Exception as e:
            errors += 1
            if errors <= 4:
                LOGGER.warning("get_messages failed at %s (try %s/4): %s", cur, errors, e)
                await asyncio.sleep(3 * errors)
                continue
            LOGGER.error("Giving up fetching messages at %s: %s", cur, e)
            if state is not None:
                state["error"] = f"{type(e).__name__}: {e}"
                state["stopped_at"] = cur
            return
        errors = 0
        for m in messages:
            yield m
        cur += len(ids)


async def get_file_det(msg, worker):
    media = getattr(msg, msg.media.value, None)
    # Link previews (web_page), polls, locations, contacts... have no file_id
    if media is None or not hasattr(media, "file_id"):
        return None, None, None
    file_id = unpack_new_file_id(media.file_id)[0] if worker == "bot" else media.file_id
    file_type = msg.media.value
    file_name = file_id if file_type == "photo" else (getattr(media, "file_name", None) or file_id)
    return file_id, file_type, file_name


async def _entry_for(msg, cat, worker, from_chat):
    """Returns (file_id, file_type, file_name) or Nones if the message is filtered out."""
    if cat in ("document", "photo", "video", "audio"):
        if msg.media and msg.media.value == cat:
            return await get_file_det(msg, worker)
    elif cat == "docvid":
        if msg.media and msg.media.value in ("document", "video"):
            return await get_file_det(msg, worker)
    elif cat == "empty":
        if msg.media:
            found = await get_file_det(msg, worker)
            if found[1]:
                return found
        # text, link previews, polls etc.: stored as a plain message and copied as-is
        if msg.text or msg.media:
            return f"{from_chat}_{msg.id}", "messages", f"message_{from_chat}_{msg.id}"
    return None, None, None


async def index_handler(panel, frm_cnl_id, worker, cat, start, end):
    from_chat = int(frm_cnl_id)
    total = end - start + 1
    cancel_kb = ui.index_kb()
    begin = INDEX.started
    scanned = found = saved = skipped = 0
    album_files = 0
    album_pos, album_ids = {}, set()  # position inside each album / albums seen
    groups = {}  # only used when MERGE_ALBUM_CAPTIONS is True
    batch = []
    state = {}

    async def flush():
        nonlocal batch, saved, skipped
        if batch:
            s_, k_ = await save_data_batch(batch)
            saved += s_
            skipped += k_
            if k_:
                LOGGER.info("Batch of %s: saved %s, skipped %s (already in database)", len(batch), s_, k_)
            batch = []

    async def add(msg, suffix="", caption=None):
        """Index one message. Returns True if it was added to the batch."""
        nonlocal found, skipped
        try:
            file_id, file_type, file_name = await _entry_for(msg, cat, worker, from_chat)
        except Exception as e:
            LOGGER.warning("Skipping message %s: %s", msg.id, e)
            skipped += 1
            return False
        if not file_name:
            return False
        batch.append(
            {
                "file_name": f"{file_name}{suffix}", "file_id": file_id,
                "from_channel": str(from_chat), "file_type": file_type,
                "message_id": msg.id, "use": "clone", "worker": worker,
                "caption": msg.caption if caption is None else caption,
            }
        )
        found += 1
        if len(batch) >= BATCH_SIZE:
            await flush()
        return True

    async with lock:
        try:
            robot = bot if worker == "bot" else user if worker == "user" else None
            if robot is None:
                await panel.show("❌ Unknown worker. Restart with /index.", ui.back_kb(), force=True)
                return

            async for msg in iter_messages(robot, from_chat, start, end, state):
                scanned += 1
                INDEX.update(scanned, found, saved, skipped)
                await panel.show(ui.index_card_live(INDEX), cancel_kb)
                if msg.empty or msg.service:
                    continue

                if msg.media_group_id:
                    gid = msg.media_group_id
                    pos = album_pos.get(gid, 0)
                    album_pos[gid] = pos + 1
                    if MERGE_ALBUM_CAPTIONS:  # needs the whole album first
                        groups.setdefault(gid, []).append(msg)
                        continue
                    # Normal mode: saved right away, in message order, nothing is deferred
                    if await add(msg, suffix=f"_group_{pos + 1}"):
                        album_files += 1
                        album_ids.add(gid)
                    continue

                await add(msg)

            for gid, group_msgs in groups.items():  # merge-captions mode only
                group_msgs.sort(key=lambda x: x.id)
                merged = "\n\n".join(m.caption for m in group_msgs if m.caption)
                for idx, gm in enumerate(group_msgs):
                    if await add(gm, suffix=f"_group_{idx + 1}", caption=merged if idx == 0 else gm.caption):
                        album_files += 1
                        album_ids.add(gid)
            await flush()
            INDEX.update(scanned, found, saved, skipped)

            elapsed = time.time() - begin
            early = "error" in state
            lines = [
                "⚠️ **Indexing stopped early**" if early else "✅ **Indexing complete**",
                ui.LINE,
                ui.row("🧾", "Scanned", f"{ui.num(scanned)} / {ui.num(total)}"),
                ui.row("📁", "Files found", ui.num(found)),
                ui.row("💾", "Saved", ui.num(saved)),
                ui.row("♻️", "Duplicates / skipped", ui.num(skipped)),
            ]
            if album_ids:
                lines.append(ui.row("📚", "Albums", f"{ui.num(len(album_ids))} albums · {ui.num(album_files)} files"))
            lines.append(ui.row("⏱", "Time taken", ui.fmt_time(elapsed)))
            if early:
                lines += [
                    "",
                    f"❌ Could not read messages from ID `{state['stopped_at']}`:",
                    f"`{ui.clean(state['error'])}`",
                    f"Run /index again starting **from message ID {state['stopped_at']}**.",
                ]
            LOGGER.info(
                "Indexed %s files (%s album files). Saved: %s, Skipped: %s%s",
                found, album_files, saved, skipped, " [STOPPED EARLY]" if early else "",
            )
            await panel.show(
                "\n".join(lines),
                Kb([[Btn("🚀 Clone now", callback_data="clone_new")], [Btn("🏠 Menu", callback_data="start_cb")]]),
                force=True,
            )
        except asyncio.CancelledError:
            try:  # keep everything found so far, albums included
                await flush()
            except Exception as e:
                LOGGER.error("Could not save the last batch on cancel: %s", e)
            raise
        except Exception as e:
            LOGGER.exception("Error during indexing")
            try:
                await flush()
            except Exception:
                pass
            await panel.show(f"❌ **Indexing failed**\n`{e}`", ui.back_kb(), force=True)
        finally:
            INDEX.finish()


@bot.on_callback_query(filters.regex(r"^cancel_index$") & filters.user(ADMINS))
async def cancel_indexing(bot, query):
    task = INDEX.task
    if task and not task.done():
        task.cancel()
        await query.answer("Cancelled")
        await ui.safe_edit(
            query.message,
            "🛑 Indexing cancelled. Files saved so far are kept.",
            ui.back_kb(),
        )
        LOGGER.info("Indexing cancelled by %s", query.from_user.id)
    else:
        await query.answer("No active indexing job.", show_alert=True)
