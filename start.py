import logging
import sys

logging.getLogger("discord.utils").setLevel(logging.ERROR)

from core import config, console, ui
from core.bot import Aiko


def main() -> int:
    check_only = "--check" in sys.argv[1:]

    console.header()
    bot = Aiko()
    loaded, failed = bot.loader.load_all()

    if check_only:
        cmds = len(bot.pending_application_commands)
        views = ui.registered_view_count()
        bot.db.close()
        if failed:
            console.fail(f"{loaded} loaded, {failed} failed")
            return 1
        console.info(f"ready · {loaded} modules · {cmds} commands · {views} persistent views")
        return 0

    if not config.TOKEN or config.TOKEN == "your_bot_token_here":
        bot.db.close()
        console.fail("DISCORD_TOKEN missing (copy .env.example to .env)")
        return 1

    try:
        bot.run(config.TOKEN)
    except KeyboardInterrupt:
        console.info("offline")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
