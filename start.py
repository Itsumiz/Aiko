import logging
import site
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_LOCAL_SITE = (
    ROOT / ".local" / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
)
if _LOCAL_SITE.is_dir():
    site.addsitedir(str(_LOCAL_SITE))

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

logging.getLogger("discord.utils").setLevel(logging.ERROR)

from core import config, console
from core.bot import Aiko


def main() -> int:
    check_only = "--check" in sys.argv[1:]

    console.header()
    bot = Aiko()
    loaded, failed = bot.loader.load_all()

    if check_only:
        cmds = len(bot.pending_application_commands)
        bot.db.close()
        if failed:
            console.fail(f"{loaded} loaded, {failed} failed")
            return 1
        console.info(f"ready · {loaded} modules · {cmds} commands")
        return 0

    if not config.TOKEN or config.TOKEN == "your_bot_token_here":
        bot.db.close()
        console.fail("DISCORD_TOKEN missing (copy .env.example to .env)")
        return 1

    try:
        bot.run(config.TOKEN)
    except KeyboardInterrupt:
        console.info("offline")
    finally:
        bot.db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
