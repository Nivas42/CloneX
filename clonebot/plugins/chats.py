# Copyright (C) 2024 @jithumon
#
# This is Chat.py (pro UI edition)
#
# This file is part of clonebot.

import asyncio

from pyrogram import filters
from pyrogram.types import InlineKeyboardButton as Btn
from pyrogram.types import InlineKeyboardMarkup as Kb

from __main__ import bot, user
from clonebot import ADMINS, LOGGER
from clonebot.db.forward_sql import add_chats, get_all_chats, remove_chats
from clonebot.utils import ui

MAX_SHOWN = 10


async def _titles(pairs):
    return await asyncio.gather(
        *[
            asyncio.gather(
                ui.chat_title(int(s), user, bot), ui.chat_title(int(d), user, bot)
            )
            for s, d in pairs
        ]
    )


# ---------------------------------------------------------------------------
# List view
# ---------------------------------------------------------------------------
async def _list_view():
    chats = list(await get_all_chats() or [])
    lines = ["🔗 **Chat Pairs**", ui.LINE]
    if not chats:
        lines += ["No pairs yet.", "", "Tap **Add pair** to forward one chat into another."]
    else:
        lines.append(f"Active pairs: `{len(chats)}`\n")
        shown = chats[:MAX_SHOWN]
        for i, ((s, d), (st, dt)) in enumerate(zip(shown, await _titles(shown)), 1):
            lines.append(f"**{i}.** `{ui.clean(st)}` ➜ `{ui.clean(dt)}`")
            lines.append(f"      `{s}` ➜ `{d}`")
        if len(chats) > MAX_SHOWN:
            lines.append(f"\n…and `{len(chats) - MAX_SHOWN}` more")
    rows = [[Btn("➕ Add pair", callback_data="chat_add")]]
    if chats:
        rows[0].append(Btn("🗑 Remove", callback_data="chat_rm"))
    rows.append([Btn("🔄 Refresh", callback_data="chats_open"), Btn("🏠 Menu", callback_data="start_cb")])
    return "\n".join(lines), Kb(rows)


@bot.on_message(filters.command(["chats", "listchats"]) & filters.user(ADMINS))
async def chats_cmd(bot, message):
    text, kb = await _list_view()
    await message.reply_text(text, quote=True, reply_markup=ui.with_close(kb))


@bot.on_callback_query(filters.regex("^chats_open$") & filters.user(ADMINS))
async def chats_open(bot, query):
    await query.answer()
    text, kb = await _list_view()
    await ui.safe_edit(query.message, text, kb)


# ---------------------------------------------------------------------------
# Add
# ---------------------------------------------------------------------------
async def _add_pair(src, dst):
    """Returns (ok, text)."""
    res = await add_chats(src, dst)
    if res == "exists":
        return False, f"ℹ️ That pair already exists.\n`{src}` ➜ `{dst}`"
    if not res:
        return False, "❌ Something went wrong while saving the pair."
    st, dt = await ui.chat_title(src, user, bot), await ui.chat_title(dst, user, bot)
    return True, f"✅ **Pair added**\n`{ui.clean(st)}` ➜ `{ui.clean(dt)}`\n`{src}` ➜ `{dst}`"


@bot.on_callback_query(filters.regex("^chat_add$") & filters.user(ADMINS))
async def chat_add(bot, query):
    await query.answer()
    chat_id, uid = query.message.chat.id, query.from_user.id
    src = await ui.ask_int(bot, chat_id, uid, "📥 **Source chat**\nSend the ID of the chat to copy FROM.")
    if src is None:
        return
    dst = await ui.ask_int(bot, chat_id, uid, "📤 **Destination chat**\nSend the ID of the chat to copy TO.")
    if dst is None:
        return
    if src == dst:
        await ui.notice(bot, chat_id, "❌ Source and destination must be different.", 10)
        return
    _, text = await _add_pair(int(src), int(dst))
    await ui.notice(bot, chat_id, text, 30, Kb([[Btn("🔗 Chat Pairs", callback_data="chats_open")]]))


@bot.on_message(filters.command("addchat") & filters.user(ADMINS))
async def addchat_cmd(bot, message):
    chat_id = message.chat.id
    await ui.delete_quiet(message)
    try:
        src, dst = int(message.command[1]), int(message.command[2])
    except (IndexError, ValueError):
        await ui.notice(bot, chat_id, "Usage: `/addchat SOURCE_ID DEST_ID`\nOr use /chats for the button flow.", 15)
        return
    _, text = await _add_pair(src, dst)
    await ui.notice(bot, chat_id, text, 30)


# ---------------------------------------------------------------------------
# Remove
# ---------------------------------------------------------------------------
async def _remove_view():
    chats = list(await get_all_chats() or [])
    if not chats:
        return "🔗 No pairs to remove.", Kb([[Btn("⬅️ Back", callback_data="chats_open")]])
    shown = chats[:MAX_SHOWN]
    rows = []
    for (s, d), (st, dt) in zip(shown, await _titles(shown)):
        label = f"🗑 {st[:14]} ➜ {dt[:14]}"
        rows.append([Btn(label, callback_data=f"rmc_{s}_{d}")])
    rows.append([Btn("⬅️ Back", callback_data="chats_open")])
    return "🗑 **Remove a pair**\n" + ui.LINE + "\nTap a pair to delete it.", Kb(rows)


@bot.on_callback_query(filters.regex("^chat_rm$") & filters.user(ADMINS))
async def chat_rm(bot, query):
    await query.answer()
    text, kb = await _remove_view()
    await ui.safe_edit(query.message, text, kb)


@bot.on_callback_query(filters.regex(r"^rmc_-?\d+_-?\d+$") & filters.user(ADMINS))
async def chat_rm_confirm(bot, query):
    _, s, d = query.data.split("_", 2)
    res = await remove_chats(int(s), int(d))
    LOGGER.info("Chat pair removed: %s -> %s (%s)", s, d, res)
    await query.answer("Pair removed" if res and res != "not found" else "Pair not found")
    text, kb = await _remove_view()
    await ui.safe_edit(query.message, text, kb)


@bot.on_message(filters.command("delchat") & filters.user(ADMINS))
async def delchat_cmd(bot, message):
    chat_id = message.chat.id
    await ui.delete_quiet(message)
    try:
        src, dst = int(message.command[1]), int(message.command[2])
    except (IndexError, ValueError):
        await ui.notice(bot, chat_id, "Usage: `/delchat SOURCE_ID DEST_ID`\nOr use /chats for the button flow.", 15)
        return
    res = await remove_chats(src, dst)
    if res == "not found":
        text = f"ℹ️ Pair not found.\n`{src}` ➜ `{dst}`"
    elif res:
        text = f"✅ Pair removed.\n`{src}` ➜ `{dst}`"
    else:
        text = "❌ Something went wrong while removing the pair."
    await ui.notice(bot, chat_id, text, 20)
