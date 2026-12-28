<a id="aiko"></a>

<div align="center">

<img src="assets/aiko.webp" alt="Aiko" width="128">

<h1>Aiko</h1>

<p>A modular, hybrid Discord server bot built with Pycord, Components V2, and SQLite.</p>

<p>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12+"></a>
  <a href="https://pycord.dev/"><img src="https://img.shields.io/badge/pycord-2.8-5865F2?style=flat-square&logo=discord&logoColor=white" alt="Pycord 2.8"></a>
  <a href="https://docs.astral.sh/uv/"><img src="https://img.shields.io/badge/uv-managed-DE5FE9?style=flat-square" alt="uv"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-22C55E?style=flat-square" alt="MIT License"></a>
</p>

<p>
  <a href="#quick-start">Quick Start</a> &bull;
  <a href="#features">Features</a> &bull;
  <a href="#modules">Modules</a> &bull;
  <a href="#writing-a-module">Writing a Module</a> &bull;
  <a href="#configuration">Configuration</a> &bull;
  <a href="#contributing">Contributing</a>
</p>

</div>

---

Aiko is a lightweight, self-hosted Discord server bot designed around drop-in modules and zero package clutter. Every command works as both a slash command and a per-server prefix command, interactive panels use Discord Components V2 that auto-renew across restarts, and all state lives in a single SQLite WAL database.

By the numbers: **19 modules**, **54 application commands** (20 user-installable across DMs & external servers), **23 persistent views**, **2 runtime dependencies** (`py-cord` and `python-dotenv`), **0 `__init__.py` files**, and **~50 MB RAM** in production.

## Quick Start

Requires Python 3.12+, [`uv`](https://docs.astral.sh/uv/), and a Discord bot application with **Message Content** and **Server Members** intents enabled in the Developer Portal.

```bash
git clone https://github.com/Itsumiz/Aiko.git
cd Aiko
uv sync
cp .env.example .env   # add your DISCORD_TOKEN
uv run start.py
```

Validate all modules and commands offline without connecting to Discord:

```bash
uv run start.py --check
```

```text
✦ Aiko
✓ automod/automod.py
✓ dev.py
✓ errors.py
✓ giveaways/giveaways.py
✓ help.py
✓ info.py
✓ logs/logs.py
✓ mod/mod.py
✓ prefix.py
✓ reminders/reminders.py
✓ roles/roles.py
✓ starboard/starboard.py
✓ sticky/sticky.py
✓ suggestions/suggestions.py
✓ tags/tags.py
✓ tempvc/tempvc.py
✓ tickets/tickets.py
✓ utility/utility.py
✓ welcome/welcome.py
● ready · 19 modules · 54 commands
```

**[`^        back to top        ^`](#aiko)**

## Features

- **Drop-in module loader** — Any `.py` file inside `modules/` (flat or nested) defining `setup(bot)` is discovered via AST and loaded automatically; `_`-prefixed helpers are ignored and hot-reloaded alongside their parent module.
- **Hybrid + user-installable commands** — Built on `discord.ext.bridge` with per-server prefixes, bare `@mention` help, safe `allowed_mentions`, and 20 global user-installable slash, User, and Message context menu commands that work in DMs, group chats, and servers without Aiko.
- **Full Components V2 UI** — Multi-container cards, inline `Section` dashboards, `MediaGallery` image grids, inline `File` downloads, and `DesignerModal` forms (`RadioGroup`, `FileUpload`, `InputText`) that auto-register, persist across restarts, and refresh in place.
- **Application emoji resolver** — Automatically syncs bot application and guild emojis (`core/emoji.py`) with permission checks and clean ASCII fallbacks whenever an icon isn't available.
- **Global fuzzy argument parsing** — Members, roles, channels, and booleans resolve by mention, ID, exact/separator-normalized name (`modlog` -> `#mod-log`), prefix, substring, or high-confidence typo match, with ambiguity guards.
- **Compound duration parser** — Parses natural durations like `10d20m4s`, `1w 2d 3h`, and `2hrs 30mins` across timeouts and slowmode.
- **Single-file SQLite WAL storage** — Per-server prefixes, tickets, mod cases, warnings, log toggles, self-role panels, tags, and live views live in `data/aiko.db` with secondary indexes and clean WAL checkpoints on shutdown.

**[`^        back to top        ^`](#aiko)**

## Modules

| Module | Commands | Summary |
| :--- | :--- | :--- |
| `mod` | `/ban`, `/fban`, `/unban`, `/kick`, `/timeout`, `/untimeout`, `/purge`, `/warn`, `/warnings`, `/delwarn`, `/clearwarns`, `/case`, `/modlog`, `/slowmode`, `/lock`, `/unlock` | Randomized ban confirmation challenges, instant force-ban, composable smart purge filters (`bots`, `"word"`, `links`, `@user`), per-server case numbering, multi-container CV2 mod logs with `MediaGallery` proof, and timeout-capped DM notices before ban/kick. |
| `automod` | `/automod` | Inline `Section` toggle dashboard for invite, link, mass-mention, spam flood, and caps filters with role/channel bypasses and automatic Mod Log case logging. |
| `tickets` | `/ticket setup\|panel\|open\|add\|remove\|rename\|claim\|transfer\|priority\|close\|list\|stats\|topic\|blacklist` | Custom topics with per-topic staff roles/categories, `RadioGroup` + `FileUpload` modal, priority levels, close-with-reason + DM transcripts, active ticket browser, staff stats, and ticket blacklist. |
| `welcome` | `/welcome [setup\|test\|clearrole]` | Join/leave CV2 cards with member avatar thumbnails, placeholders (`{user}`, `{server}`, `{count}`), and separate human/bot auto-roles. |
| `suggestions` | `/suggest`, `/suggestions [setup\|disable\|decide]` | Persistent CV2 suggestion cards with live upvote/downvote counters and staff Approve/Deny modals. |
| `giveaways` | `/giveaway [list\|start\|end\|reroll]` | Timed giveaways using compound durations (`1d12h`), persistent live entry buttons, automatic winner rolls across restarts, and rerolls. |
| `starboard` | `/starboard [setup\|threshold\|disable]` | Mirrors reacted messages to `#starboard` as CV2 cards with `MediaGallery` images, live star counts, and jump links. |
| `reminders` | `/remind`, `/reminders` | User-installable timed DM reminders (`2h30m`, `3d`) with a paginated CV2 list and inline cancel buttons. |
| `tempvc` | `/tempvc [setup\|panel\|rename\|limit\|lock\|unlock\|hide\|show\|permit\|block\|transfer\|claim]` | Join-to-Create temporary voice channels with a live CV2 control panel (Lock, Hide, Rename, Limit, `-1`/`+1`, Bitrate, Permit/Trust & Kick/Block user pickers, Transfer, Claim, Delete) and auto-cleanup when empty. |
| `sticky` | `/sticky [list\|set\|toggle\|remove]` | Debounced CV2 channel notices that automatically re-pin to the bottom of active channels. |
| `tags` | `/tag [name]\|list\|create\|edit\|delete\|info\|prefix` | Paginated CV2 tag browser with inline `Send` buttons, modal create/edit, per-server quick trigger prefix (e.g. `.rules`), and automatic reply forwarding. |
| `roles` | `/role give\|remove\|toggle\|info`, `/selfrole setup\|panel` | Hierarchy-checked role commands and persistent multi-role self-assign dropdown panels. |
| `logs` | `/logs setup\|channel\|disable` | Inline `Section` toggle dashboard for deleted/edited messages, joins/leaves, role updates, voice state, and server changes. |
| `prefix` | `/prefix list\|add\|remove\|reset` | Per-server multi-prefix manager with interactive panel and modal input. |
| `help` | `/help [query]` | Per-category paginated CV2 help browser (and bare `@mention` trigger) showing active prefix, command details, aliases, and auto-detected permissions. |
| `utility` | `/avatar`, `/banner`, `/userinfo`, `/quote`, `/timestamp`, `/snowflake`, `/color`, `/roll`, `/choose`, `/serverinfo`, `/snipe` + 7 context menus | User-installable CV2 tools (`Avatar`, `Banner`, `User Info`, `Quote`, `Extract Media`, `Inspect Raw`, `Bookmark`), `MediaGallery` avatars with inline `PNG · WEBP` links, and a `Manage Messages`-only CV2 snipe cache. |
| `info` | `/ping`, `/info` | Latency check and auto-renewing runtime status card. |
| `dev` | `/module list\|load\|unload\|reload\|sync\|emojis` | Owner-only paginated `Section` dashboard with per-module inline hot-reload, slash command sync, and live emoji refresh. |
| `errors` | *(listeners)* | Global handler for slash, prefix, view, modal, and gateway event errors with short crash IDs and optional error channel reporting. |

**[`^        back to top        ^`](#aiko)**

## Writing a Module

Drop a `.py` file anywhere under `modules/` (for example `modules/greet.py` or `modules/fun/dice.py`) with a `setup(bot)` function:

```python
import discord
from discord.ext import bridge, commands

from core import emoji, ui


class GreetView(ui.PersistentView):
    def build(self) -> None:
        btn = discord.ui.Button(
            label="Refresh",
            emoji=emoji.obj("refresh"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:greet:refresh",
        )
        btn.callback = self._refresh
        self.add_item(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(f"### {emoji.get('sparkles')} Hello\nWelcome to the server."),
                    accessory=btn,
                ),
                color=ui.ACCENT,
            )
        )

    async def _refresh(self, interaction: discord.Interaction) -> None:
        await self.renew(interaction)


class Greet(commands.Cog):
    category = "Greet"

    def __init__(self, bot):
        self.bot = bot

    @bridge.bridge_command(aliases=["hi"], description="Say hello.")
    async def greet(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=GreetView(self.bot))


def setup(bot):
    bot.add_cog(Greet(bot))
```

Load it live without restarting using `/module load greet` and `/module sync`.

### Layout

```text
Aiko/
├── start.py        # Entry point and offline --check runner
├── core/           # bot, config, console, db, emoji, loader, parsers, time, ui
└── modules/        # Drop-in feature modules (auto-discovered, no __init__.py)
```

**[`^        back to top        ^`](#aiko)**

## Configuration

Copy `.env.example` to `.env`:

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `DISCORD_TOKEN` | Yes | — | Bot token from the Discord Developer Portal |
| `DEFAULT_PREFIX` | No | `!` | Fallback prefix for servers without custom prefixes |
| `GUILD_IDS` | No | *(global)* | Comma-separated guild IDs for instant slash command sync |
| `OWNER_IDS` | No | *(app owner)* | Comma-separated user IDs allowed to run `/module` commands |
| `ERROR_CHANNEL_ID` | No | — | Text channel ID to receive unexpected crash reports |
| `DISABLED_MODULES` | No | — | Comma-separated module names or folders to skip at startup |

**[`^        back to top        ^`](#aiko)**

## Contributing

Bug reports, feature ideas, and pull requests are welcome via [GitHub Issues](https://github.com/Itsumiz/Aiko/issues). Keep modules self-contained inside `modules/`, avoid unnecessary dependencies, and run `uv run start.py --check && uv run python -m unittest discover -s tests` before opening a PR.

## Privacy & License

See [PRIVACY.md](PRIVACY.md) for what data Aiko stores and how to request removal. Released under the [MIT License](LICENSE).

**[`^        back to top        ^`](#aiko)**
