# clonebot/utils/store.py
"""Tiny JSON settings store (survives restarts). Used for the default destination."""
import json
import os
import re

PATH = os.environ.get("BOT_SETTINGS_FILE", "bot_settings.json")


def _load():
    try:
        with open(PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def get(key, default=None):
    return _load().get(key, default)


def set(key, value):  # noqa: A001 - simple store API
    data = _load()
    data[key] = value
    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, PATH)


# -- default destination channels (ordered: channel 1 gets the first files) --
def get_destinations():
    return [str(x) for x in get("destinations", [])]


def set_destinations(ids):
    set("destinations", [str(x) for x in ids])


def parse_ids(text):
    """'-1001 -1002, -1003' -> ['-1001','-1002','-1003']; None if anything is invalid."""
    parts = [p for p in re.split(r"[\s,;]+", text.strip()) if p]
    if not parts:
        return None
    out = []
    for p in parts:
        if not (p.startswith("-100") and p[1:].isdigit()):
            return None
        out.append(p)
    return out
