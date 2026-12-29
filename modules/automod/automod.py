import re
import time
from collections import OrderedDict, deque
from datetime import UTC, datetime, timedelta

import discord
from discord.ext import bridge, commands

from core import ui
from modules.automod._store import AutoModConfig, get_automod_store
from modules.automod._views import AutoModSetupView
from modules.mod._store import get_mod_store
from modules.mod._views import dispatch_case_log

_INVITE_RE = re.compile(
    r"(?:discord\.gg|discord\.com/invite|discordapp\.com/invite)/[a-zA-Z0-9-]+",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
MAX_SPAM_TRACKERS = 2000
SPAM_WINDOW_SEC = 6.0
SPAM_MAX_MSGS = 5
MENTION_LIMIT = 5


class AutoMod(commands.Cog):
    category = "AutoMod"

    def __init__(self, bot):
        self.bot = bot
        get_automod_store(bot)
        self._spam: OrderedDict[tuple[int, int], deque[float]] = OrderedDict()

    def _check_violation(self, cfg: AutoModConfig, message: discord.Message) -> str | None:
        content = message.content or ""

        if cfg.invites and _INVITE_RE.search(content):
            return "Discord invite link blocked"

        if cfg.links and _URL_RE.search(content):
            return "External link blocked"

        if cfg.mass_mentions:
            total_mentions = len(message.mentions) + len(message.role_mentions)
            if total_mentions >= MENTION_LIMIT:
                return f"Mass mentions ({total_mentions} pings)"

        if cfg.caps:
            letters = [c for c in content if c.isalpha()]
            if len(letters) >= 12:
                upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
                if upper_ratio >= 0.75:
                    return "Excessive capital letters"

        if cfg.spam:
            now = time.monotonic()
            key = (message.guild.id, message.author.id)
            bucket = self._spam.get(key)
            if bucket is None:
                bucket = deque(maxlen=SPAM_MAX_MSGS)
                self._spam[key] = bucket
                if len(self._spam) > MAX_SPAM_TRACKERS:
                    self._spam.popitem(last=False)
            else:
                self._spam.move_to_end(key)

            bucket.append(now)
            if len(bucket) >= SPAM_MAX_MSGS and (now - bucket[0]) <= SPAM_WINDOW_SEC:
                bucket.clear()
                return f"Spam flood ({SPAM_MAX_MSGS} messages in {int(SPAM_WINDOW_SEC)}s)"

        return None

    async def _enforce(self, cfg: AutoModConfig, message: discord.Message, reason: str) -> None:
        try:
            await message.delete()
        except discord.HTTPException:
            return

        guild = message.guild
        member = message.author
        if not guild or not isinstance(member, discord.Member):
            return

        mod_store = get_mod_store(self.bot)
        action_name = "automod"
        duration_label = ""
        full_reason = f"[AutoMod] {reason}"

        if cfg.action == "warn":
            action_name = "warn"
            mod_store.add_warning(guild.id, member.id, self.bot.user.id, full_reason)
        elif cfg.action == "timeout":
            if guild.me and member.top_role < guild.me.top_role and member.id != guild.owner_id:
                try:
                    await member.timeout(
                        datetime.now(UTC) + timedelta(minutes=5),
                        reason=full_reason,
                    )
                    action_name = "timeout"
                    duration_label = "5m"
                except discord.HTTPException:
                    pass

        if action_name in ("warn", "timeout"):
            case = mod_store.create_case(
                guild_id=guild.id,
                action=action_name,
                target_id=member.id,
                moderator_id=self.bot.user.id,
                reason=full_reason,
                duration=duration_label,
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
        if message.author.bot or not message.guild:
            return
        if not isinstance(message.author, discord.Member):
            return

        cfg = get_automod_store(self.bot).get(message.guild.id)
        if not cfg.any_enabled:
            return

        if message.author.guild_permissions.manage_messages or message.author.guild_permissions.administrator:
            return
        if message.channel.id in cfg.ignored_channels:
            return
        if cfg.ignored_roles and any(r.id in cfg.ignored_roles for r in message.author.roles):
            return

        violation = self._check_violation(cfg, message)
        if violation:
            await self._enforce(cfg, message, violation)

    async def _automod_main(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=AutoModSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)


    @bridge.bridge_group(
        name="automod",
        aliases=["am"],
        description="Configure automated moderation rules.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def automod(self, ctx: bridge.BridgeContext):
        await self._automod_main(ctx)

    @automod.command(name="setup", description="Interactive Auto-Mod rule dashboard.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def automod_setup(self, ctx: bridge.BridgeContext):
        await self._automod_main(ctx)


def setup(bot):
    bot.add_cog(AutoMod(bot))
