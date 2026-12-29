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

<div align="center">
  <img src="https://img.shields.io/badge/modules-33-5865F2?style=flat-square" alt="33 Modules">
  <img src="https://img.shields.io/badge/commands-75-57F287?style=flat-square" alt="75 Commands">
  <img src="https://img.shields.io/badge/persistent%20views-38-EB459E?style=flat-square" alt="38 Persistent Views">
  <img src="https://img.shields.io/badge/tests-54%20passing-22C55E?style=flat-square" alt="54 Tests Passing">
  <img src="https://img.shields.io/badge/runtime%20deps-2-F59E0B?style=flat-square" alt="2 Runtime Dependencies">
</div>

---

Aiko is a fast, self-hosted Discord server bot built around drop-in modules, native **Components V2** interfaces, and zero package clutter. Every server command works as both a `/slash` command and a per-server prefix command, interactive panels auto-renew across restarts, and all state lives in a single **SQLite WAL** database.

> **By the numbers:** **33 modules** · **75 application commands** (**23 user-installable** across DMs & external servers) · **38 persistent views** · **54 passing tests** · **2 runtime dependencies** (`py-cord`, `python-dotenv`) · **0 `__init__.py` files**.

## Features

| | Capability | What Ships in Aiko |
| :---: | :--- | :--- |
| 🎨 | **Role Studio (`/roles`)** | Live-preview Components V2 role panel builder with 3 layouts (`sections`, `buttons`, `dropdown`), 4 modes (`toggle`, `switch`, `add_only`, `remove_only`), banner/thumbnail URL & file upload, required/blocked role gates, max-roles cap, per-panel cooldowns, cross-panel exclusive groups, temporary roles with a 60s background sweeper, open/close schedule windows, 4 one-click starter packs, live member counts, click analytics, audit log channel, edit-in-place, and versioned JSON import/export. |
| 🛡️ | **Verification Gate (`/verify`)** | Hardened 4-mode verification (`button`, `rules`, `code` math challenge, `question` prompt/answer) with banner/thumbnail URL or file upload, custom accent color, custom button label/emoji/style, minimum account-age & join-age gates, verification cooldowns, one-click anti-raid lockdown with custom message, log channel, and attempt/success/failure analytics. |
| 🚨 | **Moderation & Anti-Raid** | Cases, warnings, smart composable `/purge`, timed `/tempban`, private staff `/note`s, unified `/history` dossiers, inline `/automod` dashboard, wildcard word filter + duplicate-spam + new-account age gate in `/shield`, `/panic` channel lockdown & restore, plus `/audit` actor attribution and invite tracking. |
| ✨ | **Native Components V2** | Multi-container cards, inline `Section` dashboards, `MediaGallery` image previews, inline `File` downloads, and `DesignerModal` forms (`RadioGroup`, `FileUpload`, `Checkbox`) backed by `core/ui.py`'s auto-registering `PersistentView` registry. |
| ⚡ | **Hybrid + User-Installable** | Built on `discord.ext.bridge` with per-server multi-prefixes, bare `@mention` help, safe `allowed_mentions`, and **23 global user-installable** slash & context-menu commands (including `/todo`, `/remind`, `/privacy`, `/quote`, `/avatar`, `Extract Media`, `Inspect Raw`, `Bookmark`) usable anywhere on Discord. |
| 🧩 | **Drop-In Hot-Reloadable Modules** | Any `.py` file inside `modules/` defining `setup(bot)` is AST-discovered and loaded automatically; `_`-prefixed helpers (`_store.py`, `_views.py`) hot-reload alongside their parent module via `/module reload`. |
| 🔎 | **Fuzzy Parsers & Emoji Sync** | Global typo-tolerant member, role, channel, and boolean parsing (`modlog` → `#mod-log`), natural compound durations (`10d20m4s`, `1w 2d 3h`), and automatic app/guild emoji syncing with ASCII fallbacks. |
| 🗄️ | **Single-File SQLite WAL** | All 33 modules share `data/aiko.db` in WAL mode with foreign keys enabled, secondary indexes, per-server `/backup` JSON export/restore, and `/privacy` self-service data export & erasure. |

### Spotlight: Role Studio & Verification Gate

- **Role Studio (`/roles`)** — Pick a layout (`CV2 Section Cards`, `Button Grid`, or `Dropdown Menu`, up to 25 roles per panel), choose a behavior (`Toggle`, `Switch (Unique)`, `Add-Only`, or `Remove-Only`), attach a banner/thumbnail via URL or direct `FileUpload`, set required/blocked roles, max-role caps, cooldowns, cross-panel `exclusive_group` links, per-role temporary durations (`7d`, `12h`), or relative schedule windows (`in 2h for 3d`), seed instantly from 4 **Starter Packs** (*Aesthetic Colors*, *Pronouns*, *Notification Pings*, *Interests & Games*), inspect live click/grant/removal/denied analytics with `/roles stats`, edit any published panel in place with `/roles edit`, and back up or migrate configs with `/roles export` & `/roles import`.
- **Verification Gate (`/verify`)** — Pair a Verified role (and optional Unverified role) with one of 4 modes: instant **Button**, **Rules** confirmation modal, randomized **Math Code** modal, or custom **Question** modal (up to 20 case-insensitive accepted answers). Customize the card banner/thumbnail (URL or file upload), accent color, and button label/emoji/style; enforce minimum account age (days), server join age (minutes), and retry cooldowns; toggle **Anti-Raid Lockdown** with a custom banner message; and monitor attempts, successes, and failures right in the setup dashboard.

**[`^        back to top        ^`](#aiko)**

## Why Aiko?

*SlashBot-style self-roles and server tooling — native Components V2, deeper guardrails, and zero paywalls.*

| Capability | Aiko (Self-Hosted) | Typical Hosted Role Bots (e.g. SlashBot) |
| :--- | :--- | :--- |
| **Role panel layouts** | ✅ CV2 Section Cards, Button Grids & Dropdowns (up to 25 roles/panel) | Buttons / Dropdowns (legacy embeds; some layouts limited) |
| **Images & native Components V2** | ✅ Banner & thumbnail URL **or direct file upload**, `MediaGallery`, custom accents | Basic embeds; custom images/branding often paywalled |
| **Live preview & edit-in-place** | ✅ Ephemeral Role Studio live preview + `/roles edit` updates live messages | Often requires re-creating or editing via external web dashboard |
| **Role modes & gating** | ✅ `toggle`, `switch`, `add_only`, `remove_only`, required/blocked roles, max roles, cooldowns, cross-panel exclusive groups | Core toggle/unique modes; advanced rules often gated to Pro |
| **Temporary roles & schedules** | ✅ Per-entry auto-expiring durations (60s sweeper) + open/close schedule windows | Rarely built into role panels or locked behind premium |
| **Analytics, audit log & portability** | ✅ Per-panel click/grant/removal/denied stats, audit log channel, versioned JSON export/import | Usually absent or paywalled; vendor lock-in |
| **Starter packs** | ✅ 4 one-click packs (Colors, Pronouns, Pings, Interests) auto-creating roles | Manual setup or paid templates |
| **Hardened verification gate** | ✅ 4 modes (button/rules/math/question), account & join-age gates, cooldowns, anti-raid lockdown, custom visuals | Separate bot required or paywalled security gates |
| **Cost, limits & ownership** | ✅ **Free & MIT open-source** — no paywalls, no panel caps, single SQLite file you own | Free tier panel/role limits + monthly subscriptions |

**[`^        back to top        ^`](#aiko)**

## Architecture

```mermaid
flowchart LR
    Boot["start.py (Boot & --check)"] --> Loader["core/loader.py (AST Discovery & Hot-Reload)"]
    Boot --> Bot["core/bot.py (Aiko bridge.Bot)"]
    Loader --> Modules["modules/ (33 Drop-In Modules)"]
    Modules --> Bot

    Bot --> Parsers["core/parsers.py & core/time.py"]
    Bot --> Emoji["core/emoji.py (App & Guild Emoji Sync)"]
    Bot --> UI["core/ui.py (Components V2 & 38 PersistentViews)"]
    Bot --> DB["core/db.py (SQLite WAL · data/aiko.db)"]

    UI <--> DB
    Modules <--> DB
    Modules --> Loops["Background Loops (Temp Roles, Schedules, Events, Raffles, Reminders, Tempbans)"]
    Loops <--> DB
```

**[`^        back to top        ^`](#aiko)**

## Quick Start

Requires Python 3.12+, [`uv`](https://docs.astral.sh/uv/), and a Discord bot application with **Message Content** and **Server Members** intents enabled in the Developer Portal.

```bash
git clone https://github.com/Itsumiz/Aiko.git
cd Aiko
uv sync
cp .env.example .env   # add your DISCORD_TOKEN
uv run start.py
```

Validate all modules and commands offline without connecting to Discord, and run the test suite:

```bash
uv run start.py --check
uv run python -m unittest discover -s tests
```

```text
✦ Aiko
✓ afk/afk.py
✓ announce/announce.py
✓ applications/applications.py
✓ audit/audit.py
✓ automod/automod.py
✓ boosts/boosts.py
✓ dev.py
✓ errors.py
✓ events/events.py
✓ giveaways/giveaways.py
✓ help.py
✓ info.py
✓ logs/logs.py
✓ mod/mod.py
✓ modplus/modplus.py
✓ prefix.py
✓ raffles/raffles.py
✓ reminders/reminders.py
✓ rolemenu/rolemenu.py
✓ roles/roles.py
✓ schedules/schedules.py
✓ servercfg/servercfg.py
✓ shield/shield.py
✓ starboard/starboard.py
✓ sticky/sticky.py
✓ suggestions/suggestions.py
✓ tags/tags.py
✓ tempvc/tempvc.py
✓ tickets/tickets.py
✓ todo/todo.py
✓ utility/utility.py
✓ verify/verify.py
✓ welcome/welcome.py
● ready · 33 modules · 75 commands
```

**[`^        back to top        ^`](#aiko)**

## Commands Highlights

| Area | Highlight Commands | What They Do |
| :--- | :--- | :--- |
| 🎨 **Role Studio** | `/roles`, `/roles edit`, `/roles packs`, `/roles stats`, `/roles export`, `/roles import` | Launch live-preview studio, edit live panels in place, spawn starter packs, view analytics, migrate JSON configs |
| 🛡️ **Verification** | `/verify setup`, `/verify panel` | Configure 4-mode gate, custom banner/button, age/join gates, cooldowns, and anti-raid lockdown |
| 🔨 **Mod & Shield** | `/ban`, `/tempban`, `/purge`, `/history`, `/automod`, `/shield`, `/panic` | Full moderation workflow, unified user dossiers, automod + word/dup/age shield, emergency server lockdown |
| 🎉 **Community** | `/ticket`, `/apply`, `/event create`, `/raffle start`, `/announce`, `/schedule` | Staff tickets & applications, RSVP events, weighted raffles, CV2 announcement studio & recurring posts |
| 🌐 **Anywhere (User-Install)** | `/todo`, `/remind`, `/privacy`, `/quote`, `/avatar`, `Add to Todo`, `Extract Media` | Personal checklist, DM reminders, data export/erase, and media/info tools in DMs & external servers |

**[`^        back to top        ^`](#aiko)**

## Modules

All **33 modules** auto-discovered under `modules/` (commands marked `†` are globally user-installable):

### Roles, Onboarding & Access (4)

| Module | Commands | Summary |
| :--- | :--- | :--- |
| `rolemenu` | `/roles [studio\|edit\|packs\|list\|stats\|export\|import]` | **Role Studio** — live-preview CV2 builder (`sections`, `buttons`, `dropdown`), 4 modes (`toggle`, `switch`, `add_only`, `remove_only`), banner/thumbnail URL & file upload, required/blocked roles, max roles, cooldowns, cross-panel exclusive groups, temporary roles with sweeper, schedule windows, 4 starter packs, live counts, analytics, audit log, edit-in-place, and JSON import/export. |
| `verify` | `/verify [setup\|panel]` | Customizable CV2 verification gate with 4 modes (button, rules, math code, question), banner/thumbnail/upload/accent/button styling, account-age & join-age gates, cooldowns, anti-raid lockdown, log channel, and analytics. |
| `welcome` | `/welcome [setup\|test\|clearrole]` | Join/leave CV2 cards with member avatar thumbnails, placeholders (`{user}`, `{server}`, `{count}`), and separate human/bot auto-roles. |
| `roles` | `/role [info\|give\|remove\|toggle]`, `/selfrole [setup\|panel]` | Hierarchy-checked role management commands and quick persistent multi-role self-assign dropdown panels. |

### Moderation, Safety & Logging (6)

| Module | Commands | Summary |
| :--- | :--- | :--- |
| `mod` | `/ban`, `/fban`, `/unban`, `/kick`, `/timeout`, `/untimeout`, `/purge`, `/warn`, `/warnings`, `/delwarn`, `/clearwarns`, `/case [view\|list\|reason\|delete]`, `/modlog [setup\|channel\|disable]`, `/slowmode`, `/lock`, `/unlock` | Randomized ban confirmation challenges, instant force-ban, composable smart purge filters (`bots`, `"word"`, `links`, `@user`), per-server case numbering, multi-container CV2 mod logs with `MediaGallery` proof, and timeout-capped DM notices. |
| `modplus` | `/tempban`, `/note [list\|add\|remove]`, `/history` | Timed temporary bans with automatic unban loop, private staff notes, and unified CV2 moderation dossiers (cases, warnings, notes, tempbans). |
| `automod` | `/automod [setup]` | Inline `Section` toggle dashboard for invite, link, mass-mention, spam flood, and caps filters with role/channel bypasses and automatic Mod Log case logging. |
| `shield` | `/shield [setup]`, `/panic` | Wildcard word filter (delete/warn/timeout), duplicate-message spam guard, new-account age gate (alert/timeout/kick), and one-click Panic Lockdown + Restore. |
| `logs` | `/logs [setup\|channel\|disable]` | Inline `Section` toggle dashboard for deleted/edited messages, joins/leaves, role updates, voice state, and server changes. |
| `audit` | `/audit [setup\|invites]` | Audit-log actor attribution (bans/kicks) and server invite tracking with a top-inviters leaderboard. |

### Community & Engagement (7)

| Module | Commands | Summary |
| :--- | :--- | :--- |
| `tickets` | `/ticket [setup\|panel\|open\|add\|remove\|rename\|claim\|transfer\|priority\|close\|list\|stats\|topic\|blacklist]` | Custom topics with per-topic staff roles/categories, `RadioGroup` + `FileUpload` modal, priority levels, close-with-reason + DM transcripts, active ticket browser, staff stats, and blacklist. |
| `applications` | `/apply`, `/applications [setup\|panel\|list]` | Custom server application forms with modal questionnaires, persistent apply dropdown panels, and Accept / Interview / Deny staff review cards. |
| `events` | `/event [list\|create\|cancel]` | Interactive CV2 RSVP event cards (`Going` / `Maybe` / `Decline`), host cancel/reopen controls, and automated attendee reminders. |
| `giveaways` | `/giveaway [list\|start\|end\|reroll]` | Timed giveaways using compound durations (`1d12h`), persistent live entry buttons, automatic winner rolls across restarts, and rerolls. |
| `raffles` | `/raffle [list\|start\|end\|reroll]` | Gated & weighted giveaways with required role, min account/server age gates, bonus role & booster multipliers, and a live "Check My Odds" button. |
| `suggestions` | `/suggest`, `/suggestions [setup\|disable\|decide]` | Persistent CV2 suggestion cards with live upvote/downvote counters and staff Approve/Deny modals. |
| `boosts` | `/boosts [setup\|role\|test]` | Customizable server boost thank-you cards and personal custom-color booster roles. |

### Channel Automation & Publishing (5)

| Module | Commands | Summary |
| :--- | :--- | :--- |
| `announce` | `/announce` | Live-preview Components V2 announcement card studio with modal content/color/media/links editing, saved templates, and edit-existing-message overwrite. |
| `schedules` | `/schedule [list\|create]` | One-off and recurring scheduled CV2 announcements with interactive pause/resume, post-now, and delete controls. |
| `starboard` | `/starboard [setup\|threshold\|disable]` | Mirrors reacted messages to `#starboard` as CV2 cards with `MediaGallery` images, live star counts, and jump links. |
| `sticky` | `/sticky [list\|set\|toggle\|remove]` | Debounced CV2 channel notices that automatically re-pin to the bottom of active channels. |
| `tempvc` | `/tempvc [setup\|panel\|rename\|limit\|lock\|unlock\|hide\|show\|permit\|block\|transfer\|claim]` | Join-to-Create temporary voice channels with a live CV2 control panel (lock, hide, rename, limit, bitrate, trust/block, transfer, claim, delete) and auto-cleanup when empty. |

### Personal & Utility Tools (5)

| Module | Commands | Summary |
| :--- | :--- | :--- |
| `utility` | `/avatar`†, `/banner`†, `/userinfo`†, `/quote`†, `/timestamp`†, `/snowflake`†, `/color`†, `/roll`†, `/choose`†, `/serverinfo`, `/snipe` + 7 user-installable context menus† | User-installable CV2 tools (`Avatar`, `Banner`, `User Info`, `Quote`, `Extract Media`, `Inspect Raw`, `Bookmark`), `MediaGallery` previews, and a `Manage Messages`-only snipe cache. |
| `todo` | `/todo`†, `Message: Add to Todo`† | User-installable personal CV2 checklist with High/Normal/Low priorities, open/done filters, Markdown `.md` export, and right-click message capture. |
| `reminders` | `/remind`†, `/reminders`† | User-installable timed DM reminders (`2h30m`, `3d`) with a paginated CV2 list and inline cancel buttons. |
| `tags` | `/tag [get\|list\|create\|edit\|delete\|info\|prefix]` | Paginated CV2 tag browser with inline `Send` buttons, modal create/edit, per-server quick trigger prefix (e.g. `.rules`), and reply forwarding. |
| `afk` | `/afk` | Sets AFK status with optional `[AFK]` nickname tag, notifies mentioners, and delivers a missed-ping summary with jump buttons on return. |

### Core, Config & Admin (6)

| Module | Commands | Summary |
| :--- | :--- | :--- |
| `servercfg` | `/features`, `/privacy`†, `/backup [panel]` | Per-server module enable/disable toggles, user-installable GDPR-style data export & erasure (`/privacy`), and JSON server config backup/restore. |
| `prefix` | `/prefix [list\|add\|remove\|reset]` | Per-server multi-prefix manager with interactive panel and modal input. |
| `help` | `/help` | Per-category paginated CV2 help browser (and bare `@mention` trigger) showing active prefix, command details, aliases, and auto-detected permissions. |
| `info` | `/ping`†, `/info`† | User-installable latency check and auto-renewing runtime status card. |
| `dev` | `/module [list\|load\|unload\|reload\|sync\|emojis]` | Owner-only paginated `Section` dashboard with per-module inline hot-reload, slash command sync, and live emoji refresh. |
| `errors` | *(listeners)* | Global handler for slash, prefix, view, modal, and gateway event errors with short crash IDs and optional error channel reporting. |

**[`^        back to top        ^`](#aiko)**

## Roadmap

> [!NOTE]
> The items below are **planned and not yet shipped**. Today's `/announce` command provides a live Components V2 announcement card studio, while full general-purpose embed and interaction builders are upcoming work.

- **Embed Builder** *(Planned)* — Dedicated interactive rich-embed composer with live preview, multi-field layout, author/footer/timestamp controls, and reusable templates.
- **Interaction Builder** *(Planned)* — No-code custom interactive message studio for wiring custom buttons, select menus, modals, and role/reply actions without writing a module.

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
├── modules/        # 33 drop-in feature modules (auto-discovered, 0 __init__.py)
└── tests/          # 54 unit tests covering core, modules, rolemenu, and verify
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

See [PRIVACY.md](PRIVACY.md) for what data Aiko stores and how to request removal (or run `/privacy` anywhere on Discord to export or erase your data). Released under the [MIT License](LICENSE).

**[`^        back to top        ^`](#aiko)**
