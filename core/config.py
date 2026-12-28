import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
MODULES_DIR = ROOT / "modules"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "aiko.db"

load_dotenv(ROOT / ".env")


def _csv(key: str) -> list[str]:
    raw = os.getenv(key, "")
    return [x.strip() for x in raw.split(",") if x.strip()]


def _int_csv(key: str) -> list[int]:
    return [int(x) for x in _csv(key)]


def _opt_int(key: str) -> int | None:
    raw = os.getenv(key, "").strip()
    return int(raw) if raw else None


TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
DEFAULT_PREFIX = os.getenv("DEFAULT_PREFIX", "!").strip() or "!"
GUILD_IDS = _int_csv("GUILD_IDS")
OWNER_IDS = set(_int_csv("OWNER_IDS"))
ERROR_CHANNEL_ID = _opt_int("ERROR_CHANNEL_ID")
DISABLED_MODULES = set(_csv("DISABLED_MODULES"))
