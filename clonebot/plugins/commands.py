# Copyright (C) 2024 @jithumon
#
# This is Commands.py (pro UI edition)
#
# This file is part of clonebot.

import asyncio
import os
import shutil
import sys
import time

from psutil import cpu_percent, disk_usage, virtual_memory
from pyrogram import filters
from pyrogram.enums import ChatType
from pyrogram.types import InlineKeyboardButton as Btn
from pyrogram.types import InlineKeyboardMarkup as Kb

from __main__ import bot, user
from clonebot import ADMINS, LOGGER
from clonebot.db.clone_sql import (
    get_custom_caption,
    remove_custom_caption,
    save_custom_caption,
)
from clonebot.utils import store, ui
from clonebot.utils.constants import ABT_MSG, DISCL_TXT
from clonebot.utils.control import (
    BOOT_TIME,
    PROFILE_INFO,
    PROFILES,
    TASK,
    get_profile_name,
    set_profile,
)
from clonebot.utils.util_support import humanbytes

MENU_EFFECT_ID = 5046509860389126442


# ---------------------------------------------------------------------------
# Global: Close button, prompt capture and prompt cancel
# ---------------------------------------------------------------------------
@bot.on_callback_query(filters.regex(r"^close_msg$"))
async def close_msg(bot, query):
    """Deletes the panel AND the command that requested it (private chats)."""
    await query.answer()
    msg = query.message
    request_id = ui.request_id_of(msg)
    await ui.delete_quiet(msg)
    if request_id and msg.chat.type == ChatType.PRIVATE:
        try:
            await bot.delete_messages(msg.chat.id, request_id)
        except Exception:
            pass


@bot.on_callback_query(filters.regex(r"^ask_cancel$"))
async def ask_cancel(bot, query):
    fut = ui.PENDING.get(query.from_user.id)
    if fut and not fut.done():
        fut.set_result(None)
    else:  # stale prompt (e.g. after a restart)
        await ui.delete_quiet(query.message)
    await query.answer("Cancelled")


@bot.on_message(filters.private & filters.text & filters.user(ADMINS), group=-1)
async def capture_input(bot, message):
    """Feeds the admin's next text message to a waiting prompt (see ui.ask_text)."""
    fut = ui.PENDING.get(message.from_user.id)
    if not fut or fut.done():
        return
    if message.text.startswith("/"):
        fut.set_result(None)  # a command cancels the prompt and still runs
        return
    fut.set_result(message)
    await ui.delete_quiet(message)  # the typed ID / text never stays in the chat
    message.stop_propagation()


# ---------------------------------------------------------------------------
# Start / Help / About / Disclaimer
# ---------------------------------------------------------------------------
@bot.on_message(filters.command("start") & filters.private)
async def start_cmd(bot, message):
    is_admin = message.from_user.id in ADMINS
    text = ui.start_text(message.from_user, TASK, is_admin)
    kb = ui.main_menu(is_admin)
    try:
        sent = await bot.send_message(
            message.chat.id, text, reply_markup=kb,
            message_effect_id=MENU_EFFECT_ID, link_preview_options=ui.NO_PREVIEW,
        )
    except Exception:
        sent = await bot.send_message(
            message.chat.id, text, reply_markup=kb, link_preview_options=ui.NO_PREVIEW
        )
    ui.remember_request(sent, message)  # Close will also remove your /start


@bot.on_callback_query(filters.regex(r"^start_cb$"))
async def start_cb(bot, query):
    await query.answer()
    is_admin = query.from_user.id in ADMINS
    await ui.safe_edit(
        query.message, ui.start_text(query.from_user, TASK, is_admin), ui.main_menu(is_admin)
    )


@bot.on_message(filters.command("help") & filters.private)
async def help_cmd(bot, message):
    await message.reply_text(
        ui.HELP_TEXT, quote=True, reply_markup=ui.with_close(ui.back_kb()), link_preview_options=ui.NO_PREVIEW
    )


@bot.on_callback_query(filters.regex(r"^help_cb$"))
async def help_cb(bot, query):
    await query.answer()
    await ui.safe_edit(query.message, ui.HELP_TEXT, ui.back_kb())


@bot.on_callback_query(filters.regex(r"^about$"))
async def about_cb(bot, query):
    await query.answer()
    await ui.safe_edit(query.message, ABT_MSG, ui.back_kb())


@bot.on_callback_query(filters.regex(r"^disc_"))
async def disclaimer_cb(bot, query):
    await query.answer()
    await ui.safe_edit(query.message, DISCL_TXT, ui.back_kb())


# ---------------------------------------------------------------------------
# Settings (speed profile + caption)
# ---------------------------------------------------------------------------
async def _dest_lines():
    ids = store.get_destinations()
    if not ids:
        return ["🎯 Destination: `not set` (you will be asked on /clone)"]
    titles = await asyncio.gather(*[ui.chat_title(int(i), user, bot) for i in ids[:5]])
    lines = [f"🎯 Destination{'s' if len(ids) > 1 else ''}:"]
    lines += [f"   `#{n}` `{ui.clean(t)}` (`{i}`)" for n, (i, t) in enumerate(zip(ids, titles), 1)]
    if len(ids) > 5:
        lines.append(f"   …and `{len(ids) - 5}` more")
    return lines


async def _settings_view():
    caption = await get_custom_caption()
    cur = get_profile_name()
    has_dest = bool(store.get_destinations())
    lines = [
        "⚙️ **Settings**",
        ui.LINE,
        ui.row("🎚", "Clone speed", cur),
        ui.row("📝", "Custom caption", "ON" if caption else "OFF"),
        *await _dest_lines(),
        "",
    ]
    lines += [f"{PROFILE_INFO[n][0]} **{n}** · {PROFILE_INFO[n][1]}" for n in PROFILES]
    lines += [
        "",
        "Speed changes apply to a running task from its next cycle and last until "
        "restart. Set `CLONE_SPEED` in `.env` to make one permanent.",
    ]
    kb = Kb(
        [
            [
                Btn(("✅ " if n == cur else "") + f"{PROFILE_INFO[n][0]} {n}", callback_data=f"speed_{n}")
                for n in PROFILES
            ],
            [Btn("🎯 Set destination", callback_data="dest_set")]
            + ([Btn("🧹 Clear", callback_data="dest_clear")] if has_dest else []),
            [Btn("📝 Caption", callback_data="caption_view")],
            [Btn("🏠 Menu", callback_data="start_cb")],
        ]
    )
    return "\n".join(lines), kb


@bot.on_message(filters.command("settings") & filters.user(ADMINS))
async def settings_cmd(bot, message):
    text, kb = await _settings_view()
    await message.reply_text(text, quote=True, reply_markup=ui.with_close(kb))


@bot.on_callback_query(filters.regex(r"^settings_open$") & filters.user(ADMINS))
async def settings_open(bot, query):
    await query.answer()
    text, kb = await _settings_view()
    await ui.safe_edit(query.message, text, kb)


@bot.on_callback_query(filters.regex(r"^speed_(SAFE|FAST|TURBO)$") & filters.user(ADMINS))
async def speed_set(bot, query):
    name = query.data.split("_", 1)[1]
    set_profile(name)
    LOGGER.info("Speed profile switched to %s", name)
    await query.answer(f"Speed set to {name}")
    text, kb = await _settings_view()
    await ui.safe_edit(query.message, text, kb)


# -- permanent destination ---------------------------------------------------
async def _ask_destinations(chat_id, user_id):
    resp = await ui.ask_text(
        bot, chat_id, user_id,
        "🎯 **Default destination**\n"
        "Send one or more channel IDs separated by space or new line.\n"
        f"Order matters: channel 1 receives the first `{ui.num(980000)}` files, "
        "channel 2 the next batch, and so on.\n"
        "Example: `-1001234567890`",
    )
    if resp is None:
        return None
    ids = store.parse_ids(resp.text or "")
    if not ids:
        await ui.notice(bot, chat_id, "❌ Invalid. Every ID must look like `-1001234567890`.", 10)
        return None
    store.set_destinations(ids)
    LOGGER.info("Default destination set: %s", ids)
    return ids


@bot.on_message(filters.command("setdest") & filters.user(ADMINS))
async def setdest_cmd(bot, message):
    args = message.command[1:]
    await ui.delete_quiet(message)
    if args:
        ids = store.parse_ids(" ".join(args))
        if not ids:
            await ui.notice(bot, message.chat.id, "❌ Usage: `/setdest -1001234567890 [more IDs]`", 10)
            return
        store.set_destinations(ids)
    else:
        ids = await _ask_destinations(message.chat.id, message.from_user.id)
        if not ids:
            return
    await ui.notice(
        bot, message.chat.id,
        "✅ **Default destination saved**\n" + "\n".join(await _dest_lines()) +
        "\n\n/clone will now start without asking.", 30,
    )


@bot.on_message(filters.command("cleardest") & filters.user(ADMINS))
async def cleardest_cmd(bot, message):
    await ui.delete_quiet(message)
    store.set_destinations([])
    await ui.notice(bot, message.chat.id, "🧹 Default destination cleared.", 10)


@bot.on_callback_query(filters.regex(r"^dest_set$") & filters.user(ADMINS))
async def dest_set(bot, query):
    await query.answer()
    ids = await _ask_destinations(query.message.chat.id, query.from_user.id)
    text, kb = await _settings_view()
    if ids:
        await ui.notice(bot, query.message.chat.id, "✅ Default destination saved.", 8)
    await ui.safe_edit(query.message, text, kb)


@bot.on_callback_query(filters.regex(r"^dest_clear$") & filters.user(ADMINS))
async def dest_clear(bot, query):
    store.set_destinations([])
    await query.answer("Destination cleared")
    text, kb = await _settings_view()
    await ui.safe_edit(query.message, text, kb)


# -- caption -----------------------------------------------------------------
async def _caption_view():
    caption = await get_custom_caption()
    if caption:
        text = (
            "📝 **Custom caption**\n" + ui.LINE + "\n"
            f"{caption}\n\n"
            "`{file_name}` is replaced by the real file name. It is applied to "
            "every file during clone."
        )
        rows = [[Btn("✏️ Change", callback_data="caption_set"), Btn("🗑 Remove", callback_data="caption_remove")]]
    else:
        text = (
            "📝 **Custom caption**\n" + ui.LINE + "\n"
            "No custom caption set. Original captions are kept.\n\n"
            "Tip: use `{file_name}` to insert the file name."
        )
        rows = [[Btn("✏️ Set caption", callback_data="caption_set")]]
    rows.append([Btn("⬅️ Back", callback_data="settings_open")])
    return text, Kb(rows)


@bot.on_callback_query(filters.regex(r"^caption_view$") & filters.user(ADMINS))
async def caption_view(bot, query):
    await query.answer()
    text, kb = await _caption_view()
    await ui.safe_edit(query.message, text, kb)


@bot.on_callback_query(filters.regex(r"^caption_set$") & filters.user(ADMINS))
async def caption_set(bot, query):
    await query.answer()
    chat_id = query.message.chat.id
    resp = await ui.ask_text(
        bot, chat_id, query.from_user.id,
        "✏️ Send the new caption now. Formatting is kept; use `{file_name}` for the file name.",
    )
    if resp is None:
        return
    ok = await save_custom_caption(resp.text.html)
    await ui.notice(bot, chat_id, "✅ Caption saved." if ok else "❌ Could not save the caption.", 8)
    text, kb = await _caption_view()
    await ui.safe_edit(query.message, text, kb)


@bot.on_callback_query(filters.regex(r"^caption_remove$") & filters.user(ADMINS))
async def caption_remove(bot, query):
    ok = await remove_custom_caption()
    await query.answer("Removed" if ok else "Nothing to remove")
    text, kb = await _caption_view()
    await ui.safe_edit(query.message, text, kb)


# Classic commands still work
@bot.on_message(filters.command("setcaption") & filters.user(ADMINS))
async def setcaption_cmd(bot, message):
    reply = message.reply_to_message
    if not reply or not (reply.text or reply.caption):
        await message.reply_text(
            "❌ Reply to a message that has text with `/setcaption`.\n"
            "Use `{file_name}` for the file name. Or use /settings for the button flow.",
            quote=True,
        )
        return
    html = (reply.text or reply.caption).html
    ok = await save_custom_caption(html)
    text, kb = await _caption_view()
    await message.reply_text(("✅ Saved.\n\n" if ok else "❌ Could not save.\n\n") + text, quote=True, reply_markup=ui.with_close(kb))


@bot.on_message(filters.command("removecaption") & filters.user(ADMINS))
async def removecaption_cmd(bot, message):
    ok = await remove_custom_caption()
    await ui.delete_quiet(message)
    await ui.notice(bot, message.chat.id, "✅ Custom caption removed." if ok else "❌ No custom caption set.", 10)


@bot.on_message(filters.command("showcaption") & filters.user(ADMINS))
async def showcaption_cmd(bot, message):
    text, kb = await _caption_view()
    await message.reply_text(text, quote=True, reply_markup=ui.with_close(kb))


# ---------------------------------------------------------------------------
# Tools: server stats, logs, restart
# ---------------------------------------------------------------------------
def _tools_kb():
    return Kb(
        [
            [Btn("📊 Server", callback_data="server_open"), Btn("📄 Logs", callback_data="logs_send")],
            [Btn("🔄 Restart", callback_data="restart_ask")],
            [Btn("🏠 Menu", callback_data="start_cb")],
        ]
    )


@bot.on_callback_query(filters.regex(r"^tools_open$") & filters.user(ADMINS))
async def tools_open(bot, query):
    await query.answer()
    await ui.safe_edit(query.message, "🧰 **Tools**\n" + ui.LINE + "\nChoose an option.", _tools_kb())


async def _server_text():
    t0 = time.time()
    await bot.get_me()
    ping = (time.time() - t0) * 1000
    cpu = await asyncio.to_thread(cpu_percent, 0.4)
    ram = virtual_memory()
    total, used, free = shutil.disk_usage(".")
    disk = disk_usage("/").percent
    return "\n".join(
        [
            "📊 **Server**",
            ui.LINE,
            ui.row("🏓", "Ping", f"{ping:.0f} ms"),
            ui.row("⏱", "Uptime", ui.fmt_time(time.time() - BOOT_TIME)),
            "",
            f"🧠 CPU `{ui.bar(cpu, 10)}` `{cpu:.0f}%`",
            f"💾 RAM `{ui.bar(ram.percent, 10)}` `{ram.percent:.0f}%`",
            f"   `{humanbytes(ram.used)}` used of `{humanbytes(ram.total)}`",
            f"💽 Disk `{ui.bar(disk, 10)}` `{disk:.0f}%`",
            f"   `{humanbytes(used)}` used · `{humanbytes(free)}` free",
            "",
            ui.row("🗄", "Database", "SQLite"),
            f"🕒 Updated `{ui.now_ist()}`",
        ]
    )


_SERVER_KB = Kb([[Btn("🔄 Refresh", callback_data="server_open"), Btn("⬅️ Back", callback_data="tools_open")]])


@bot.on_message(filters.command("server") & filters.user(ADMINS))
async def server_cmd(bot, message):
    await message.reply_text(await _server_text(), quote=True, reply_markup=ui.with_close(_SERVER_KB))


@bot.on_callback_query(filters.regex(r"^server_open$") & filters.user(ADMINS))
async def server_open(bot, query):
    await query.answer()
    await ui.safe_edit(query.message, await _server_text(), _SERVER_KB)


async def _send_logs(message):
    try:
        await message.reply_document("logs.txt")
    except Exception as e:
        await message.reply_text(f"❌ `{e}`")


@bot.on_message(filters.command("logs") & filters.user(ADMINS))
async def logs_cmd(bot, message):
    await _send_logs(message)


@bot.on_callback_query(filters.regex(r"^logs_send$") & filters.user(ADMINS))
async def logs_send(bot, query):
    await query.answer("Sending logs…")
    await _send_logs(query.message)


def _restart_confirm_text():
    extra = "\n\n⚠️ A clone is running. Progress is saved and can be resumed." if TASK.running else ""
    return "🔄 **Restart the bot?**" + extra


_RESTART_KB = Kb([[Btn("✅ Yes, restart", callback_data="restart_yes"), Btn("❌ No", callback_data="tools_open")]])


@bot.on_message(filters.command("restart") & filters.user(ADMINS))
async def restart_cmd(bot, message):
    await message.reply_text(_restart_confirm_text(), quote=True, reply_markup=ui.with_close(_RESTART_KB))


@bot.on_callback_query(filters.regex(r"^restart_ask$") & filters.user(ADMINS))
async def restart_ask(bot, query):
    await query.answer()
    await ui.safe_edit(query.message, _restart_confirm_text(), _RESTART_KB)


@bot.on_callback_query(filters.regex(r"^restart_yes$") & filters.user(ADMINS))
async def restart_yes(bot, query):
    await query.answer("Restarting…")
    LOGGER.warning("Restarting bot from the restart button")
    await ui.safe_edit(query.message, "🔄 Restarting…")
    await asyncio.sleep(3)
    try:
        shutil.rmtree("clonebot/.downloads/")
    except Exception as e:
        LOGGER.warning("Could not clean downloads: %s", e)
    os.execv(sys.executable, ["python3", "-m", "clonebot"] + sys.argv[1:])
