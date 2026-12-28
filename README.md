# ✦ Aiko

Modular hybrid Discord bot built with **Pycord 2.8** (Components V2 + Bridge) and **uv**.

```text
Aiko/
├── start.py          # Start script
├── core/
│   ├── bot.py        # Aiko(bridge.Bot) — slash + prefix commands
│   ├── config.py     # .env config
│   ├── console.py    # Minimal colored terminal UI
│   ├── db.py         # SQLite store (per-server prefixes)
│   ├── loader.py     # Auto-discovery + hot-reload
│   └── ui.py         # Components V2 helpers + auto-renewing PersistentView
└── modules/          # Drop any .py file or folder here
    ├── errors.py     # Global error handler (slash, prefix, views, modals, events)
    ├── help.py       # /help, !help (dynamic prefix, groups, permissions, aliases)
    ├── info.py       # /ping, /info (persistent V2 card)
    ├── prefix.py     # /prefix list|add|remove|reset (persistent V2 panel)
    ├── dev.py        # /module list|load|unload|reload|sync (persistent V2 panel)
    ├── logs/         # /logs setup|channel|disable (toggleable V2 audit logs)
    ├── roles/        # /role give|remove|toggle|info + /selfrole setup|panel
    ├── mod/          # /ban, /fban, /kick, /timeout, /purge, /warn, /case, /modlog, /slowmode, /lock
    ├── utility.py    # /userinfo, /serverinfo, /avatar, /snipe (manage_messages)
    ├── tags/         # /tag browse|get|create|edit|delete|info|prefix + quick trigger
    └── tickets/      # /ticket setup|panel|open|add|remove|rename|close (persistent V2)
```

## Run

```bash
uv sync
cp .env.example .env   # add DISCORD_TOKEN
uv run start.py
```

Offline check:
```bash
uv run start.py --check
```

> Enable **Message Content Intent** in the Discord Developer Portal for prefix commands.

## Adding a Module

Drop a file anywhere in `modules/` (e.g. `modules/fun.py` or `modules/mod/ban.py`):

```python
import discord
from discord.ext import bridge, commands

from core import ui


class FunView(ui.PersistentView):
    def build(self) -> None:
        btn = discord.ui.Button(label="Refresh", custom_id="aiko:fun:refresh")
        btn.callback = self._refresh
        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("### ✦ Hello"),
                discord.ui.ActionRow(btn),
                color=ui.ACCENT,
            )
        )

    async def _refresh(self, interaction: discord.Interaction) -> None:
        await self.renew(interaction)


class Fun(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @bridge.bridge_command(description="Say hi.")
    async def hi(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=FunView(self.bot))


def setup(bot):
    bot.add_cog(Fun(bot))
```

- Every `ui.PersistentView` subclass auto-registers on startup and module reload (`timeout=None`, never expires).
- Every `@bridge.bridge_command` / `@bridge.bridge_group` works as both `/slash` and `<prefix>command`.
