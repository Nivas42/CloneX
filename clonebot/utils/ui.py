# clonebot/utils/ui.py
"""Shared UI helpers: cards, progress bars, keyboards, safe editing, prompts."""
import asyncio
import time
from collections import OrderedDict
from datetime import datetime

import pytz
from pyrogram import filters
from pyrogram.errors import FloodWait, MessageIdInvalid, MessageNotModified
from pyrogram.types import InlineKeyboardButton as Btn
from pyrogram.types import InlineKeyboardMarkup as Kb
from pyrogram.types import LinkPreviewOptions

from clonebot import LOGGER

IST = pytz.timezone("Asia/Kolkata")
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
LINE = "━━━━━━━━━━━━━━━━━━"

BADGES = {
    "idle": "🟢 Idle",
    "running": "🔵 Running",
    "sleeping": "😴 Cooling down",
    "paused": "⏸ Paused",
    "stopping": "⏹ Stopping",
}


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def now_ist(fmt="%I:%M:%S %p"):
    return datetime.now(IST).strftime(fmt)


def fmt_time(sec):
    sec = max(int(sec), 0)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    if d:
        return f"{d}d {h}h {m}m"
    if h:
        return f"{h}h {m}m {s}s"
    return f"{m}m {s}s"


def num(n):
    return f"{int(n):,}"


def bar(pct, width=12):
    pct = max(0, min(100, pct))
    filled = round(width * pct / 100)
    return "▰" * filled + "▱" * (width - filled)


def clean(text):
    """Make a chat title safe to place inside backticks."""
    return str(text).replace("`", "'")


def row(icon, label, value):
    return f"{icon} {label}: `{value}`"


# ---------------------------------------------------------------------------
# Texts
# ---------------------------------------------------------------------------
def start_text(user, task=None, is_admin=False):
    name = clean(user.first_name or "there")
    lines = [
        f"👋 **Hey {name}!**",
        "",
        "I clone and forward files between channels and groups using a "
        "user session, so no admin rights are needed on the source.",
        "",
    ]
    if is_admin:
        if task is not None:
            lines.append(f"📌 Status: {BADGES.get(task.state, task.state)}")
        lines.append("Pick an action below 👇")
    else:
        lines.append("Use the buttons below to learn more.")
    lines += ["", f"🆔 Your ID: `{user.id}`"]
    return "\n".join(lines)


HELP_TEXT = "\n".join(
    [
        "📖 **Help Center**",
        LINE,
        "**🚀 Clone**",
        "`/index` – scan a channel into the database",
        "`/clone` – choose destination and start",
        "`/reclone` – resume an unfinished task",
        "`/status` – what the bot is doing now (index / clone)",
        "`/cleardb` – wipe indexed files",
        "`/setdest` – save a permanent destination (`/cleardest` removes it)",
        "",
        "**📡 Live forward**",
        "`/chats` – manage source ➜ destination pairs",
        "`/addchat SRC DST` · `/delchat SRC DST`",
        "`/fwdstatus` – live forward statistics",
        "",
        "**⚙️ Settings & tools**",
        "`/settings` – speed profile and caption",
        "`/server` · `/logs` · `/restart`",
        "",
        "💡 Every command is also available from the menu buttons.",
    ]
)


# ---------------------------------------------------------------------------
# Keyboards
# ---------------------------------------------------------------------------
# Remembers which user message each bot panel answers, so Close can remove both.
_REQUESTS = OrderedDict()


def remember_request(bot_msg, user_msg):
    _REQUESTS[(bot_msg.chat.id, bot_msg.id)] = user_msg.id
    while len(_REQUESTS) > 500:
        _REQUESTS.popitem(last=False)


def request_id_of(msg):
    """ID of the user's command this panel answers (reply target or remembered)."""
    return _REQUESTS.pop((msg.chat.id, msg.id), None) or getattr(msg, "reply_to_message_id", None)


def close_btn(label="✖️ Close"):
    return Btn(label, callback_data="close_msg")


def with_close(kb):
    """Return the keyboard with a Close button appended (idempotent)."""
    if kb is None:
        return Kb([[close_btn()]])
    rows = [list(r) for r in kb.inline_keyboard]
    if any(getattr(b, "callback_data", None) == "close_msg" for r in rows for b in r):
        return kb
    rows.append([close_btn()])
    return Kb(rows)


def index_kb():
    return Kb([[Btn("🛑 Cancel indexing", callback_data="cancel_index")]])


def main_menu(is_admin):
    if not is_admin:
        return Kb(
            [
                [Btn("❓ Help", callback_data="help_cb"), Btn("ℹ️ About", callback_data="about")],
                [Btn("⚠️ Disclaimer", callback_data="disc_str")],
                [close_btn()],
            ]
        )
    return Kb(
        [
            [Btn("🔍 Index Channel", callback_data="idx_start"), Btn("🚀 Clone", callback_data="clone_open")],
            [Btn("📡 Live Forward", callback_data="fwd_open"), Btn("🔗 Chat Pairs", callback_data="chats_open")],
            [Btn("⚙️ Settings", callback_data="settings_open"), Btn("🧰 Tools", callback_data="tools_open")],
            [Btn("❓ Help", callback_data="help_cb"), Btn("ℹ️ About", callback_data="about")],
            [close_btn()],
        ]
    )


def back_kb(target="start_cb", label="🏠 Menu"):
    return Kb([[Btn(label, callback_data=target)]])


def task_kb(t):
    first = (
        Btn("▶️ Resume", callback_data="ct_resume")
        if t.paused
        else Btn("⏸ Pause", callback_data="ct_pause")
    )
    return Kb(
        [
            [first, Btn("⏹ Stop", callback_data="ct_stop")],
            [Btn("🔄 Refresh", callback_data="ct_refresh")],
        ]
    )


# ---------------------------------------------------------------------------
# Clone cards
# ---------------------------------------------------------------------------
def clone_card(t, profile):
    total, done = t.total, t.processed
    pct = min(done / total * 100, 100) if total else 0
    elapsed = max(time.time() - t.started, 1)
    rate = done / elapsed
    eta = (max(total - done, 0) / rate) if rate > 0 else 0
    head = {
        "running": "🚀 **Cloning in progress**",
        "sleeping": "😴 **Cooling down**",
        "paused": "⏸ **Paused**",
        "stopping": "⏹ **Stopping…**",
    }.get(t.state, "🚀 **Cloning**")
    lines = [
        head,
        LINE,
        f"`{bar(pct)}` **{pct:.1f}%**",
        "",
        row("📦", "Done", f"{num(done)} / {num(total)}"),
        row("❌", "Failed", num(t.failed)),
        row("⚡", "Speed", f"{rate * 60:.1f} files/min"),
        row("⏱", "Elapsed", fmt_time(elapsed)),
        row("⏳", "ETA", fmt_time(eta) if done else "calculating"),
        row("📡", "Channel", t.channel_label),
        row("🎚", "Profile", profile),
    ]
    if t.last_ok:
        lines.append(row("✅", "Last file", t.last_ok))
    if t.state == "sleeping":
        left = max(t.wake_at - time.time(), 0)
        lines += ["", f"😴 {t.sleep_reason} · resuming in `{fmt_time(left)}`"]
    elif t.state == "paused":
        lines += ["", "⏸ Paused. Tap **Resume** to continue."]
    lines += ["", f"🕒 Updated `{now_ist()}`"]
    return "\n".join(lines)


def clone_final_card(outcome, t, detail="", per_channel=None):
    heads = {
        "done": "✅ **Clone completed**",
        "stopped": "⏹ **Clone stopped**",
        "access": "🚫 **Channel access error**",
        "error": "❌ **Clone failed**",
    }
    elapsed = time.time() - t.started
    lines = [
        heads.get(outcome, "ℹ️ **Clone finished**"),
        LINE,
        row("📦", "Forwarded", num(t.processed - t.failed)),
        row("❌", "Failed", num(t.failed)),
        row("🎯", "Progress", f"{num(t.processed)} / {num(t.total)}"),
        row("⏱", "Time taken", fmt_time(elapsed)),
    ]
    if per_channel and len(per_channel) > 1:
        lines += ["", "📡 **Channels**"]
        lines += [f"`#{n}` `{cid}` · `{num(c)}`" for n, cid, c in per_channel]
    if outcome == "stopped":
        lines += ["", "💾 Progress is saved. Tap **Resume** to continue."]
    elif outcome in ("access", "error"):
        lines += ["", f"`{clean(detail)}`", ""]
        lines.append(
            "Fix the access, then tap **Resume**."
            if outcome == "access"
            else "Progress is saved. You can resume."
        )
    return "\n".join(lines)


def clone_final_kb(outcome):
    rows = []
    if outcome in ("stopped", "access", "error"):
        rows.append([Btn("▶️ Resume", callback_data="clone_resume")])
    rows.append([Btn("🏠 Menu", callback_data="start_cb")])
    return Kb(rows)


def index_card(scanned, total, files, saved, skipped, start_time, label=""):
    elapsed = max(time.time() - start_time, 1)
    speed = scanned / elapsed
    shown = min(scanned, total) if total else scanned
    pct = min(scanned / total * 100, 100) if total else 0
    eta = (max(total - scanned, 0) / speed) if speed > 0 else 0
    return "\n".join(
        [
            "🔍 **Indexing…**",
            LINE,
            *([f"📡 `{clean(label)}`"] if label else []),
            f"`{bar(pct)}` **{pct:.1f}%**",
            "",
            row("🧾", "Scanned", f"{num(shown)} / {num(total)}"),
            row("📁", "Files found", num(files)),
            row("💾", "Saved", num(saved)),
            row("♻️", "Skipped", num(skipped)),
            row("⚡", "Speed", f"{speed:.1f} msg/s"),
            row("⏱", "Elapsed", fmt_time(elapsed)),
            row("⏳", "ETA", fmt_time(eta)),
            "",
            f"🕒 Updated `{now_ist()}`",
        ]
    )


def index_card_live(ix):
    return index_card(ix.scanned, ix.total, ix.found, ix.saved, ix.skipped, ix.started, ix.label)


# ---------------------------------------------------------------------------
# Editing / deleting helpers
# ---------------------------------------------------------------------------
_BG = set()


async def delete_quiet(msg):
    """Delete a message; never raises. Failures are logged so they can be diagnosed."""
    try:
        await msg.delete()
    except MessageIdInvalid:
        pass  # already gone
    except FloodWait as e:
        await asyncio.sleep(e.value + 1)
        try:
            await msg.delete()
        except Exception:
            pass
    except Exception as e:
        LOGGER.warning("Could not delete message %s: %s", getattr(msg, "id", "?"), e)


def schedule_delete(msg, secs):
    """Delete a message after `secs` seconds (best effort, lost on restart)."""

    async def _go():
        await asyncio.sleep(secs)
        await delete_quiet(msg)

    t = asyncio.create_task(_go())
    _BG.add(t)
    t.add_done_callback(_BG.discard)


async def notice(bot, chat_id, text, secs=20, kb=None):
    """Send a short-lived message that removes itself."""
    msg = await bot.send_message(
        chat_id, text, reply_markup=with_close(kb), link_preview_options=NO_PREVIEW
    )
    schedule_delete(msg, secs)
    return msg


async def safe_edit(msg, text, kb=None):
    """Edit a message (Close button added), waiting out FloodWait once."""
    kb = with_close(kb)
    for _ in range(2):
        try:
            await msg.edit_text(text, reply_markup=kb, link_preview_options=NO_PREVIEW)
            return True
        except MessageNotModified:
            return True
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
        except Exception as e:
            LOGGER.warning("Edit failed: %s", e)
            return False
    return False


class Panel:
    """One live message that keeps being edited. It can be moved or closed."""

    def __init__(self, msg, interval=8):
        self.msg = msg
        self.interval = interval
        self.dead = False  # True after the user closed/deleted the message
        self._last = 0.0
        self._mute_until = 0.0

    async def _resend(self, text, kb):
        try:
            self.msg = await self.msg._client.send_message(
                self.msg.chat.id, text, reply_markup=kb, link_preview_options=NO_PREVIEW
            )
            self.dead = False
        except Exception as e:
            LOGGER.warning("Panel resend failed: %s", e)

    async def show(self, text, kb=None, force=False):
        kb = with_close(kb)
        now = time.time()
        if self.dead:
            if force:  # final results are always delivered
                await self._resend(text, kb)
            return
        if not force and (now - self._last < self.interval or now < self._mute_until):
            return
        if force and now < self._mute_until:
            await asyncio.sleep(self._mute_until - now)
        self._last = time.time()
        try:
            await self.msg.edit_text(text, reply_markup=kb, link_preview_options=NO_PREVIEW)
        except MessageNotModified:
            pass
        except MessageIdInvalid:
            self.dead = True
            if force:
                await self._resend(text, kb)
        except FloodWait as e:
            self._mute_until = time.time() + e.value + 1
        except Exception as e:
            LOGGER.warning("Panel edit failed: %s", e)


async def relocate(panel, bot, chat_id, text, kb):
    """Move a live panel to a fresh message at the bottom of the chat."""
    new = await bot.send_message(
        chat_id, text, reply_markup=with_close(kb), link_preview_options=NO_PREVIEW
    )
    if panel is not None:
        old = panel.msg
        panel.msg = new
        panel.dead = False
        panel._last = time.time()
        if old is not None:
            await delete_quiet(old)
    return new


# ---------------------------------------------------------------------------
# Chat helpers
# ---------------------------------------------------------------------------
_TITLES = {}


async def chat_title(chat_id, *clients):
    """Best-effort chat name (cached). Falls back to the numeric ID."""
    if chat_id in _TITLES:
        return _TITLES[chat_id]
    for c in clients:
        if c is None:
            continue
        try:
            chat = await c.get_chat(chat_id)
            title = chat.title or chat.first_name or str(chat_id)
            _TITLES[chat_id] = title
            return title
        except Exception:
            continue
    return str(chat_id)


# ---------------------------------------------------------------------------
# Prompts (replace listen_message): cancellable with a button or any /command
# ---------------------------------------------------------------------------
PENDING = {}  # user_id -> Future waiting for that admin's next text message


async def ask_text(bot, chat_id, user_id, prompt, timeout=300):
    """Ask a question and wait for a text reply. Returns the Message, or None."""
    old = PENDING.pop(user_id, None)
    if old and not old.done():
        old.set_result(None)
    fut = asyncio.get_running_loop().create_future()
    PENDING[user_id] = fut
    prompt_msg = await bot.send_message(
        chat_id,
        f"{prompt}\n\nTap Cancel or send /cancel to abort.",
        reply_markup=Kb([[Btn("✖️ Cancel", callback_data="ask_cancel")]]),
        link_preview_options=NO_PREVIEW,
    )
    try:
        return await asyncio.wait_for(fut, timeout)
    except asyncio.TimeoutError:
        await notice(bot, chat_id, "⌛ Timed out. Please start again.", 10)
        return None
    finally:
        if PENDING.get(user_id) is fut:
            del PENDING[user_id]
        await delete_quiet(prompt_msg)


async def ask_int(bot, chat_id, user_id, prompt, *, prefix=None, timeout=300, tries=3):
    """Ask for a numeric ID. Returns the text, or None if cancelled / timed out."""
    for _ in range(tries):
        resp = await ask_text(bot, chat_id, user_id, prompt, timeout)
        if resp is None:
            return None
        text = (resp.text or "").strip()  # reply is already deleted by capture_input
        try:
            int(text)
        except ValueError:
            await notice(bot, chat_id, "❌ Please send a numeric ID like `-1001234567890`.", 8)
            continue
        if prefix and not text.startswith(prefix):
            await notice(bot, chat_id, f"❌ The ID should start with `{prefix}`.", 8)
            continue
        return text
    await notice(bot, chat_id, "🚫 Too many invalid attempts. Cancelled.", 8)
    return None
