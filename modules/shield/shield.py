import fnmatch
import time
from collections import OrderedDict, deque
from datetime import UTC, datetime, timedelta

import discord
from discord.ext import bridge, commands

from core import emoji, ui
from modules.mod._store import get_mod_store
from modules.mod._views import dispatch_case_log
from modules.shield._store import ShieldConfig, get_shield_store
from modules.shield._views import PanicLockdownView, ShieldSetupView

MAX_DUP_TRACKERS = 2000
DUP_WINDOW_SEC = 20.0


def _match_word(content: str, patterns: list[str]) -> str | None:
    low = content.lower()
    tokens = low.split()
    for pat in patterns:
        if "*" in pat or "?" in pat:
            if fnmatch.fnmatch(low, f"*{pat}*") or any(fnmatch.fnmatch(tok, pat) for tok in tokens):
                return pat
        elif pat in low:
            return pat
    return None


class Shield(commands.Cog):
    category = "Shield"

    def __init__(self, bot):
        self.bot = bot
        get_shield_store(bot)
        self._dups: OrderedDict[tuple[int, int], deque[tuple[float, str]]] = OrderedDict()

    async def _send_alert(self, guild: discord.Guild, cfg: ShieldConfig, view: discord.ui.DesignerView) -> None:
        ch_id = cfg.alert_channel_id or get_mod_store(self.bot).get_modlog_channel(guild.id)
        if not ch_id:
            return
        ch = guild.get_channel(ch_id)
        if isinstance(ch, discord.TextChannel):
            try:
                await ch.send(view=view)
            except discord.HTTPException:
                pass

    async def _enforce_message(self, cfg: ShieldConfig, message: discord.Message, reason: str) -> None:
        try:
            await message.delete()
        except discord.HTTPException:
            return

        guild = message.guild
        member = message.author
        if not guild or not isinstance(member, discord.Member):
            return

        mod_store = get_mod_store(self.bot)
        full_reason = f"[Shield] {reason}"
        action_name = ""
        dur = ""

        if cfg.word_action == "warn":
            mod_store.add_warning(guild.id, member.id, self.bot.user.id, full_reason)
            action_name = "warn"
        elif cfg.word_action == "timeout":
            if guild.me and member.top_role < guild.me.top_role and member.id != guild.owner_id:
                try:
                    await member.timeout(datetime.now(UTC) + timedelta(minutes=5), reason=full_reason)
                    action_name = "timeout"
                    dur = "5m"
                except discord.HTTPException:
                    pass

        if action_name:
            case = mod_store.create_case(
                guild_id=guild.id,
                action=action_name,
                target_id=member.id,
                mod_id=self.bot.user.id,
                reason=full_reason,
                duration=dur,
                channel_id=message.channel.id,
            )
            await dispatch_case_log(
                self.bot,
                guild,
                case,
                target=member,
                moderator=guild.me,
                channel=message.channel if isinstance(message.channel, discord.TextChannel) else None,
            )

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
            return
        if message.author.guild_permissions.manage_messages or message.author.guild_permissions.administrator:
            return

        cfg = get_shield_store(self.bot).get(message.guild.id)
        content = (message.content or "").strip()
        if not content:
            return

        # 1. Word / wildcard blacklist
        if cfg.blocked_words:
            hit = _match_word(content, cfg.blocked_words)
            if hit:
                await self._enforce_message(cfg, message, f"Blocked word filter (`{hit}`)")
                return

        # 2. Duplicate message detection
        if cfg.dup_spam and len(content) >= 4:
            now = time.monotonic()
            norm = " ".join(content.lower().split())
            key = (message.guild.id, message.author.id)
            bucket = self._dups.get(key)
            if bucket is None:
                bucket = deque(maxlen=10)
                self._dups[key] = bucket
                if len(self._dups) > MAX_DUP_TRACKERS:
                    self._dups.popitem(last=False)
            else:
                self._dups.move_to_end(key)

            bucket.append((now, norm))
            recent_same = sum(1 for ts, txt in bucket if (now - ts) <= DUP_WINDOW_SEC and txt == norm)
            if recent_same >= cfg.dup_threshold:
                bucket.clear()
                await self._enforce_message(cfg, message, f"Duplicate message spam ({cfg.dup_threshold}x)")

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        cfg = get_shield_store(self.bot).get(member.guild.id)
        if cfg.min_account_days <= 0:
            return

        age_days = (datetime.now(UTC) - member.created_at).days
        if age_days >= cfg.min_account_days:
            return

        taken = "Flagged for review"
        if cfg.age_action == "timeout" and member.guild.me and member.top_role < member.guild.me.top_role:
            try:
                await member.timeout(
                    datetime.now(UTC) + timedelta(hours=1),
                    reason=f"[Shield] Account age {age_days}d < {cfg.min_account_days}d",
                )
                taken = "Timed out (`1h`)"
            except discord.HTTPException:
                pass
        elif cfg.age_action == "kick" and member.guild.me and member.top_role < member.guild.me.top_role:
            try:
                await member.kick(reason=f"[Shield] Account age {age_days}d < {cfg.min_account_days}d")
                taken = "Auto-kicked"
            except discord.HTTPException:
                pass

        created = discord.utils.format_dt(member.created_at, style="R")
        alert_view = discord.ui.DesignerView(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {emoji.get('warn')} New-Account Alert\n"
                        f"{member.mention} (`{member}` · `{member.id}`)\n"
                        f"**Created** {created} (`{age_days}d` < `{cfg.min_account_days}d` min)\n"
                        f"**Action** {taken}"
                    ),
                    accessory=discord.ui.Thumbnail(member.display_avatar.url),
                ),
                color=ui.YELLOW,
            )
        )
        await self._send_alert(member.guild, cfg, alert_view)

    async def _shield_main(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=ShieldSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="shield",
        aliases=["antiraid", "guard"],
        description="Configure word filters, duplicate-spam detection, and new-account age gates.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def shield(self, ctx: bridge.BridgeContext):
        await self._shield_main(ctx)

    @shield.command(name="setup", description="Interactive Shield dashboard.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def shield_setup(self, ctx: bridge.BridgeContext):
        await self._shield_main(ctx)

    @bridge.bridge_command(
        name="panic",
        aliases=["raidlock", "serverlock"],
        description="Open the server-wide Panic Lockdown control card.",
        default_member_permissions=discord.Permissions(manage_channels=True),
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_channels=True)
    @commands.bot_has_permissions(manage_channels=True)
    async def panic(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=PanicLockdownView(self.bot, guild_id=ctx.guild.id), ephemeral=True)


def setup(bot):
    bot.add_cog(Shield(bot))
