# clonebot/utils/control.py
"""
Shared runtime state used by several plugins.

* Speed profiles (can be switched at runtime from /settings)
* CloneTask: one object that tells every plugin whether a clone is running,
  and lets the Pause / Resume / Stop buttons talk to the running loop.
"""
import asyncio
import os
import time

BOOT_TIME = time.time()

# ---------------------------------------------------------------------------
# Speed profiles (USER session path only)
#   SAFE  = slowest, lowest risk for the account
#   FAST  = ~3x quicker (recommended)
#   TURBO = quickest, relies on FloodWait retries (highest risk)
# ---------------------------------------------------------------------------
PROFILES = {
    "SAFE": {
        "per_file": (3, 8),
        "c": (250, 300), "c_pause": (250, 500),
        "b": (1500, 2000), "b_pause": (1000, 1200),
        "a": (5000, 6000), "a_pause": (1500, 2000),
        "m": (10000, 15300), "m_pause": (2000, 3000),
    },
    "FAST": {
        "per_file": (1, 3),
        "c": (400, 500), "c_pause": (60, 120),
        "b": (2000, 2500), "b_pause": (300, 500),
        "a": (6000, 7000), "a_pause": (600, 900),
        "m": (12000, 15000), "m_pause": (900, 1200),
    },
    "TURBO": {
        "per_file": (0.5, 1.5),
        "c": (800, 1000), "c_pause": (30, 60),
        "b": (3000, 4000), "b_pause": (180, 300),
        "a": (8000, 9000), "a_pause": (300, 600),
        "m": (15000, 20000), "m_pause": (600, 900),
    },
}
PROFILE_INFO = {
    "SAFE": ("🐢", "Slowest · lowest ban risk"),
    "FAST": ("⚡", "About 3x faster · recommended"),
    "TURBO": ("🚀", "Fastest · highest ban risk"),
}

_current = os.environ.get("CLONE_SPEED", "FAST").upper()
if _current not in PROFILES:
    _current = "FAST"


def get_profile_name():
    return _current


def get_profile():
    return PROFILES[_current]


def set_profile(name):
    global _current
    name = str(name).upper()
    if name in PROFILES:
        _current = name
        return True
    return False


# ---------------------------------------------------------------------------
# Clone task state
# ---------------------------------------------------------------------------
class CloneTask:
    """States: idle -> running <-> sleeping / paused -> stopping -> idle"""

    def __init__(self):
        self.task = None  # keeps a reference to the asyncio task
        self.panel = None  # the live status message (can be moved by /status)
        self.state = "idle"
        self._reset_fields()

    def _reset_fields(self):
        self.paused = False
        self.stop_requested = False
        self.total = 0
        self.base = 0  # files already done in earlier runs (resume)
        self.processed = 0  # done in this run (ok + failed)
        self.failed = 0
        self.started = time.time()
        self.channel_label = "-"
        self.last_ok = None
        self.sleep_reason = ""
        self.wake_at = 0.0

    # -- lifecycle ----------------------------------------------------------
    def start(self, total, base=0):
        self._reset_fields()
        self.total = total
        self.base = base
        self.state = "running"

    def finish(self):
        self.state = "idle"
        self.paused = False
        self.stop_requested = False
        self.task = None
        self.panel = None

    @property
    def running(self):
        return self.state != "idle"

    @property
    def overall(self):
        """Files handled across all runs, used to pick the destination channel."""
        return self.base + self.processed

    # -- controls (called from buttons) ------------------------------------
    def pause(self):
        if self.running and not self.stop_requested:
            self.paused = True
            self.state = "paused"

    def resume(self):
        if self.running and not self.stop_requested:
            self.paused = False
            self.state = "running"

    def stop(self):
        if self.running:
            self.stop_requested = True
            self.paused = False
            self.state = "stopping"

    # -- used by the loop ---------------------------------------------------
    def mark(self, state):
        """Set running/sleeping without overriding paused/stopping."""
        if not (self.paused or self.stop_requested):
            self.state = state

    async def checkpoint(self):
        """Block here while paused."""
        while self.paused and not self.stop_requested:
            await asyncio.sleep(1)

    async def sleep(self, seconds):
        """Sleep, but wake up early if Stop is pressed. Returns True if stopped."""
        end = time.monotonic() + seconds
        while not self.stop_requested:
            left = end - time.monotonic()
            if left <= 0:
                return False
            await asyncio.sleep(min(left, 1))
        return True


TASK = CloneTask()


class IndexTask:
    """Live state of the running /index job (so /status can show it)."""

    def __init__(self):
        self.running = False
        self.panel = None
        self.task = None
        self._reset()

    def _reset(self):
        self.scanned = self.total = self.found = self.saved = self.skipped = 0
        self.started = time.time()
        self.label = ""

    def start(self, total, label=""):
        self._reset()
        self.total = total
        self.label = label
        self.running = True

    def update(self, scanned, found, saved, skipped):
        self.scanned, self.found, self.saved, self.skipped = scanned, found, saved, skipped

    def finish(self):
        self.running = False
        self.panel = None
        self.task = None


INDEX = IndexTask()
