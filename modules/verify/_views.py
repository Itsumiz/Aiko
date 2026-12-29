import math
import random
import re
import time
from collections import OrderedDict
from datetime import UTC, datetime, timedelta

import discord

from core import emoji, time as timeutil, ui
from modules.verify._store import (
    DEFAULT_LOCKDOWN_MESSAGE,
    MAX_ACCOUNT_AGE_DAYS,
    MAX_ANSWER_LENGTH,
    MAX_BUTTON_LABEL,
    MAX_COOLDOWN_SECONDS,
    MAX_EMOJI_LENGTH,
    MAX_JOIN_AGE_MINUTES,
    MAX_LOCKDOWN_MESSAGE,
    MAX_QUESTION_PROMPT,
    MAX_URL_LENGTH,
    VALID_BUTTON_STYLES,
    VerifyConfig,
    clamp_button_label,
    clamp_lockdown_message,
    get_verify_store,
    is_http_url,
    normalize_question_answers,
    parse_accent_color,
    validate_button_style,
    validate_http_url,
    validate_mode,
    validate_non_negative_int,
)

_CUSTOM_EMOJI_RE = re.compile(r"^<a?:[a-zA-Z0-9_]+:\d+>$")
_BMP_EMOJI = frozenset(
    "✨⭐❤️❤✅❌⚡☀️☀☁️☁❄️❄⚠️⚠♻️♻⏰⏱️⏳⌛⚙️⚙⚔️⚔️🛡️🛡✉️✉✏️✏✒️✒✂️✂✔️✔✖️✖➕➖➗♾️❗❓‼️⁉️☑️⭕⛔🚫🔴🟠🟡🟢🔵🟣⚫⚪🟤"
)

_COLOR_PRESETS: tuple[tuple[str, str], ...] = (
    ("Default (Green)", "default"),
    ("Blurple (#5865F2)", "5865F2"),
    ("Mint Green (#57F287)", "57F287"),
    ("Soft Pink (#F47FFF)", "F47FFF"),
    ("Sky Cyan (#38BDF8)", "38BDF8"),
    ("Coral Red (#ED4245)", "ED4245"),
)

_MODE_LABELS: dict[str, str] = {
    "button": "One-Click",
    "rules": "Rules Agreement",
    "code": "Challenge",
    "question": "Question",
}

MAX_COOLDOWN_ENTRIES = 10_000


class VerifyCooldowns:
    """Bounded in-memory per-(guild, user) cooldown tracker."""

    def __init__(self, max_entries: int = MAX_COOLDOWN_ENTRIES):
        self._max_entries = max_entries
        self._entries: OrderedDict[tuple[int, int], float] = OrderedDict()

    def remaining(
        self,
        guild_id: int,
        user_id: int,
        cooldown_seconds: int,
        *,
        now: float | None = None,
    ) -> float:
        if cooldown_seconds <= 0:
            return 0.0
        key = (guild_id, user_id)
        last = self._entries.get(key)
        if last is None:
            return 0.0
        cur = time.monotonic() if now is None else now
        rem = cooldown_seconds - (cur - last)
        if rem <= 0:
            self._entries.pop(key, None)
            return 0.0
        return rem

    def mark(self, guild_id: int, user_id: int, *, now: float | None = None) -> None:
        key = (guild_id, user_id)
        cur = time.monotonic() if now is None else now
        self._entries[key] = cur
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def clear(self, guild_id: int | None = None, user_id: int | None = None) -> None:
        if guild_id is None and user_id is None:
            self._entries.clear()
            return
        for key in list(self._entries):
            g_id, u_id = key
            if (guild_id is None or g_id == guild_id) and (user_id is None or u_id == user_id):
                self._entries.pop(key, None)


def get_verify_cooldowns(bot) -> VerifyCooldowns:
    if not hasattr(bot, "_verify_cooldowns"):
        bot._verify_cooldowns = VerifyCooldowns()
    return bot._verify_cooldowns


def parse_safe_emoji(raw: str | None) -> discord.PartialEmoji | str | None:
    """Validate a custom or Unicode emoji so Discord never rejects it with HTTP 400."""
    if not raw:
        return None
    s = raw.strip()
    if not s:
        return None
    if _CUSTOM_EMOJI_RE.match(s):
        return discord.PartialEmoji.from_str(s)
    if len(s) > 10 or any(c.isascii() and (c.isalnum() or c.isspace()) for c in s):
        return None
    if any(ord(c) >= 0x1F000 for c in s) or "\uFE0F" in s or any(c in _BMP_EMOJI for c in s):
        return s
    return None


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


async def _run_prechecks(
    bot,
    interaction: discord.Interaction,
    cfg: VerifyConfig,
    *,
    now_utc: datetime | None = None,
    now_mono: float | None = None,
) -> bool:
    """Enforce verification gates in strict order:
    lockdown -> already verified -> account age -> join age -> cooldown.
    """
    guild = interaction.guild
    member = interaction.user
    if not guild or not isinstance(member, discord.Member):
        await interaction.response.send_message(
            view=ui.err("Verification isn't fully configured yet."),
            ephemeral=True,
        )
        return False

    # 1. Lockdown (anti-raid)
    if cfg.lockdown:
        get_verify_store(bot).record_failure(guild.id)
        await interaction.response.send_message(
            view=ui.card(
                f"{emoji.get('lock')} Verification Locked",
                cfg.lockdown_message,
                color=ui.RED,
            ),
            ephemeral=True,
        )
        return False

    # 2. Already verified
    v_role = guild.get_role(cfg.verified_role_id) if cfg.verified_role_id else None
    if v_role and v_role in member.roles:
        await interaction.response.send_message(
            view=ui.notice(f"{emoji.get('ok')} You are already verified!"),
            ephemeral=True,
        )
        return False

    if not cfg.verified_role_id:
        await interaction.response.send_message(
            view=ui.err("Verification isn't fully configured yet."),
            ephemeral=True,
        )
        return False

    now = now_utc or datetime.now(UTC)

    # 3. Minimum account age (days)
    if cfg.min_account_age_days > 0 and getattr(member, "created_at", None) is not None:
        required_age = timedelta(days=cfg.min_account_age_days)
        age = now - _ensure_utc(member.created_at)
        if age < required_age:
            get_verify_store(bot).record_failure(guild.id)
            rem_secs = max(1, math.ceil((required_age - age).total_seconds()))
            unit = "day" if cfg.min_account_age_days == 1 else "days"
            await interaction.response.send_message(
                view=ui.warn(
                    f"Your Discord account must be at least **{cfg.min_account_age_days} {unit}** old to verify. "
                    f"Please try again in `{timeutil.format_duration(rem_secs)}`."
                ),
                ephemeral=True,
            )
            return False

    # 4. Minimum server join age (minutes)
    if cfg.min_join_age_minutes > 0 and getattr(member, "joined_at", None) is not None:
        required_join = timedelta(minutes=cfg.min_join_age_minutes)
        in_guild = now - _ensure_utc(member.joined_at)
        if in_guild < required_join:
            get_verify_store(bot).record_failure(guild.id)
            rem_secs = max(1, math.ceil((required_join - in_guild).total_seconds()))
            unit = "minute" if cfg.min_join_age_minutes == 1 else "minutes"
            await interaction.response.send_message(
                view=ui.warn(
                    f"You must be in this server for at least **{cfg.min_join_age_minutes} {unit}** before verifying. "
                    f"Please try again in `{timeutil.format_duration(rem_secs)}`."
                ),
                ephemeral=True,
            )
            return False

    # 5. Per-user attempt cooldown (seconds)
    if cfg.verify_cooldown_seconds > 0:
        rem = get_verify_cooldowns(bot).remaining(
            guild.id,
            member.id,
            cfg.verify_cooldown_seconds,
            now=now_mono,
        )
        if rem > 0:
            get_verify_store(bot).record_failure(guild.id)
            await interaction.response.send_message(
                view=ui.warn(
                    f"Please wait **{timeutil.format_duration(math.ceil(rem))}** before trying to verify again."
                ),
                ephemeral=True,
            )
            return False

    return True


async def _grant_verified(
    bot,
    interaction: discord.Interaction,
    cfg: VerifyConfig,
    *,
    skip_prechecks: bool = False,
    now_utc: datetime | None = None,
    now_mono: float | None = None,
) -> None:
    if not skip_prechecks:
        if not await _run_prechecks(bot, interaction, cfg, now_utc=now_utc, now_mono=now_mono):
            return

    guild = interaction.guild
    member = interaction.user
    if not guild or not isinstance(member, discord.Member) or not cfg.verified_role_id:
        return await interaction.response.send_message(
            view=ui.err("Verification isn't fully configured yet."),
            ephemeral=True,
        )

    v_role = guild.get_role(cfg.verified_role_id)
    if not v_role or not guild.me or v_role >= guild.me.top_role or v_role.managed:
        get_verify_store(bot).record_failure(guild.id)
        return await interaction.response.send_message(
            view=ui.err("I can't assign the verified role — ask staff to check role hierarchy."),
            ephemeral=True,
        )

    if v_role in member.roles:
        return await interaction.response.send_message(
            view=ui.notice(f"{emoji.get('ok')} You are already verified!"),
            ephemeral=True,
        )

    try:
        await member.add_roles(v_role, reason="Passed verification gate")
        if cfg.unverified_role_id:
            u_role = guild.get_role(cfg.unverified_role_id)
            if u_role and u_role in member.roles and u_role < guild.me.top_role:
                await member.remove_roles(u_role, reason="Passed verification gate")
    except discord.HTTPException:
        get_verify_store(bot).record_failure(guild.id)
        return await interaction.response.send_message(
            view=ui.err("Couldn't update your roles. Please notify staff."),
            ephemeral=True,
        )

    if cfg.verify_cooldown_seconds > 0:
        get_verify_cooldowns(bot).mark(guild.id, member.id, now=now_mono)

    total = get_verify_store(bot).record_verified(guild.id, member.id)
    await interaction.response.send_message(
        view=ui.card(
            f"{emoji.get('ok')} Verified!",
            f"Granted {v_role.mention}. Welcome to **{guild.name}**!",
            color=ui.GREEN,
            footer=f"Member #{total} verified",
        ),
        ephemeral=True,
    )

    if cfg.log_channel_id:
        log_ch = guild.get_channel(cfg.log_channel_id)
        if isinstance(log_ch, discord.TextChannel):
            created = discord.utils.format_dt(member.created_at, style="R")
            try:
                await log_ch.send(
                    view=discord.ui.DesignerView(
                        discord.ui.Container(
                            discord.ui.Section(
                                discord.ui.TextDisplay(
                                    f"### {emoji.get('ok')} Member Verified\n"
                                    f"{member.mention} (`{member}`)\n"
                                    f"**Mode** `{cfg.mode}` · **Account Created** {created}"
                                ),
                                accessory=discord.ui.Thumbnail(member.display_avatar.url),
                            ),
                            color=ui.GREEN,
                        )
                    )
                )
            except discord.HTTPException:
                pass


async def _refresh_guild_gate_panels(bot, guild_id: int) -> None:
    """Best-effort refresh of tracked live VerifyGateView panels in a guild."""
    db = getattr(bot, "db", None)
    if not db or not hasattr(db, "get_live_views"):
        return
    gate_key = VerifyGateView.view_key()
    for msg_id, ch_id, view_key, state in db.get_live_views():
        if view_key != gate_key or state.get("guild_id") != guild_id:
            continue
        channel = bot.get_channel(ch_id) if hasattr(bot, "get_channel") else None
        if channel is None:
            continue
        try:
            msg = await channel.fetch_message(msg_id)
            await msg.edit(view=VerifyGateView(bot, guild_id=guild_id))
        except discord.HTTPException:
            pass


def _record_mode_failure(bot, interaction: discord.Interaction, cfg: VerifyConfig) -> None:
    guild = interaction.guild
    guild_id = guild.id if guild else interaction.guild_id
    if guild_id:
        if cfg.verify_cooldown_seconds > 0 and interaction.user:
            get_verify_cooldowns(bot).mark(guild_id, interaction.user.id)
        get_verify_store(bot).record_failure(guild_id)


def _fresh_cfg(bot, interaction: discord.Interaction, fallback: VerifyConfig) -> VerifyConfig:
    guild_id = interaction.guild.id if interaction.guild else interaction.guild_id
    if guild_id:
        return get_verify_store(bot).get(guild_id)
    return fallback


class RulesAgreeModal(discord.ui.DesignerModal):
    def __init__(self, bot, cfg: VerifyConfig):
        self.bot = bot
        self.cfg = cfg
        self.agree = discord.ui.Checkbox(default=False)
        self.pledge = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="I have read and agree to follow all server rules", value="yes"),
                discord.RadioGroupOption(label="I do not agree", value="no"),
            ]
        )
        super().__init__(
            discord.ui.Label("Rules Agreement", self.pledge),
            discord.ui.Label("Confirm Human Member", self.agree, description="Check to complete verification"),
            title="Rules Verification",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        cfg = _fresh_cfg(self.bot, interaction, self.cfg)
        if not await _run_prechecks(self.bot, interaction, cfg):
            return
        if self.pledge.value != "yes" or not self.agree.value:
            _record_mode_failure(self.bot, interaction, cfg)
            return await interaction.response.send_message(
                view=ui.warn("You must agree to the server rules and check the confirmation box."),
                ephemeral=True,
            )
        await _grant_verified(self.bot, interaction, cfg, skip_prechecks=True)


class MathVerifyModal(discord.ui.DesignerModal):
    def __init__(self, bot, cfg: VerifyConfig):
        self.bot = bot
        self.cfg = cfg
        a = random.randint(4, 19)
        b = random.randint(3, 15)
        self.expected = str(a + b)
        self.ans = discord.ui.InputText(placeholder=f"Enter the sum of {a} + {b}", max_length=6)
        super().__init__(
            discord.ui.Label(f"Quick Check: What is {a} + {b}?", self.ans),
            title="Verification Challenge",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        cfg = _fresh_cfg(self.bot, interaction, self.cfg)
        if not await _run_prechecks(self.bot, interaction, cfg):
            return
        if (self.ans.value or "").strip() != self.expected:
            _record_mode_failure(self.bot, interaction, cfg)
            return await interaction.response.send_message(
                view=ui.err("Incorrect answer — click Verify to try again."),
                ephemeral=True,
            )
        await _grant_verified(self.bot, interaction, cfg, skip_prechecks=True)


class QuestionVerifyModal(discord.ui.DesignerModal):
    def __init__(self, bot, cfg: VerifyConfig):
        self.bot = bot
        self.cfg = cfg
        prompt = cfg.question_prompt.strip() or "Answer the server verification question."
        self.ans = discord.ui.InputText(
            placeholder="Type your answer...",
            max_length=MAX_ANSWER_LENGTH,
        )
        super().__init__(
            discord.ui.TextDisplay(prompt),
            discord.ui.Label("Your Answer", self.ans),
            title="Verification Question",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        cfg = _fresh_cfg(self.bot, interaction, self.cfg)
        if not await _run_prechecks(self.bot, interaction, cfg):
            return
        if not cfg.has_question():
            return await interaction.response.send_message(
                view=ui.err("Verification question isn't configured yet — ask staff to set one."),
                ephemeral=True,
            )
        if not cfg.check_answer(self.ans.value):
            _record_mode_failure(self.bot, interaction, cfg)
            return await interaction.response.send_message(
                view=ui.err("Incorrect answer — please try again."),
                ephemeral=True,
            )
        await _grant_verified(self.bot, interaction, cfg, skip_prechecks=True)


class VerifyCopyModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "VerifySetupView"):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent
        cfg = get_verify_store(bot).get(guild_id)

        self.title_in = discord.ui.InputText(value=cfg.title, max_length=100)
        self.desc_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            value=cfg.description,
            max_length=1000,
        )
        self.mode_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(
                    label="One-Click Button",
                    value="button",
                    description="Instant verification on click",
                    default=cfg.mode == "button",
                ),
                discord.RadioGroupOption(
                    label="Rules Agreement Modal",
                    value="rules",
                    description="Radio + checkbox confirmation",
                    default=cfg.mode == "rules",
                ),
                discord.RadioGroupOption(
                    label="Math Challenge Modal",
                    value="code",
                    description="Simple addition check",
                    default=cfg.mode == "code",
                ),
                discord.RadioGroupOption(
                    label="Question & Answer Modal",
                    value="question",
                    description="Custom prompt + accepted answer(s)",
                    default=cfg.mode == "question",
                ),
            ]
        )
        super().__init__(
            discord.ui.Label("Panel Title", self.title_in),
            discord.ui.Label("Panel Description / Rules Summary", self.desc_in),
            discord.ui.Label("Verification Mode", self.mode_in),
            title="Customize Verification Gate",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            mode = validate_mode(self.mode_in.value)
        except ValueError as exc:
            return await interaction.response.send_message(
                view=ui.err(str(exc)),
                ephemeral=True,
            )
        get_verify_store(self.bot).update(
            self.guild_id,
            title=(self.title_in.value or "Server Verification").strip(),
            description=(self.desc_in.value or "").strip(),
            mode=mode,
        )
        await self.parent.renew(interaction, guild_id=self.guild_id)


class VerifySafetyModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "VerifySetupView"):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent
        cfg = get_verify_store(bot).get(guild_id)

        self.account_age_in = discord.ui.InputText(
            placeholder=f"0 = off (0–{MAX_ACCOUNT_AGE_DAYS})",
            value=str(cfg.min_account_age_days),
            max_length=6,
            required=False,
        )
        self.join_age_in = discord.ui.InputText(
            placeholder=f"0 = off (0–{MAX_JOIN_AGE_MINUTES})",
            value=str(cfg.min_join_age_minutes),
            max_length=6,
            required=False,
        )
        self.cooldown_in = discord.ui.InputText(
            placeholder=f"0 = off (0–{MAX_COOLDOWN_SECONDS})",
            value=str(cfg.verify_cooldown_seconds),
            max_length=6,
            required=False,
        )
        self.lockdown_msg_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder=DEFAULT_LOCKDOWN_MESSAGE,
            value=cfg.lockdown_message,
            max_length=MAX_LOCKDOWN_MESSAGE,
            required=False,
        )
        super().__init__(
            discord.ui.Label("Min Account Age (days, 0=off)", self.account_age_in),
            discord.ui.Label("Min Server Join Age (minutes, 0=off)", self.join_age_in),
            discord.ui.Label("Attempt Cooldown (seconds, 0=off)", self.cooldown_in),
            discord.ui.Label("Lockdown Message", self.lockdown_msg_in),
            title="Verification Gates & Safety",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        try:
            min_account_days = validate_non_negative_int(
                self.account_age_in.value,
                name="Minimum account age (days)",
                maximum=MAX_ACCOUNT_AGE_DAYS,
            )
            min_join_minutes = validate_non_negative_int(
                self.join_age_in.value,
                name="Minimum join age (minutes)",
                maximum=MAX_JOIN_AGE_MINUTES,
            )
            cooldown_seconds = validate_non_negative_int(
                self.cooldown_in.value,
                name="Cooldown (seconds)",
                maximum=MAX_COOLDOWN_SECONDS,
            )
        except ValueError as exc:
            return await interaction.response.send_message(
                view=ui.err(str(exc)),
                ephemeral=True,
            )

        updated = get_verify_store(self.bot).update(
            self.guild_id,
            min_account_age_days=min_account_days,
            min_join_age_minutes=min_join_minutes,
            verify_cooldown_seconds=cooldown_seconds,
            lockdown_message=clamp_lockdown_message(self.lockdown_msg_in.value),
        )
        await self.parent.renew(interaction, guild_id=self.guild_id)
        if updated.lockdown:
            await _refresh_guild_gate_panels(self.bot, self.guild_id)


class VerifyQuestionModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "VerifySetupView"):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent
        cfg = get_verify_store(bot).get(guild_id)

        self.prompt_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="e.g. What is the secret word hidden in #rules?",
            value=cfg.question_prompt,
            max_length=MAX_QUESTION_PROMPT,
            required=False,
        )
        self.answers_in = discord.ui.InputText(
            style=discord.InputTextStyle.paragraph,
            placeholder="One answer per line or comma-separated (case-insensitive)",
            value="\n".join(cfg.question_answers),
            max_length=1000,
            required=False,
        )
        super().__init__(
            discord.ui.Label("Verification Question", self.prompt_in),
            discord.ui.Label(
                "Accepted Answer(s)",
                self.answers_in,
                description="Trimmed & case-insensitive; never logged",
            ),
            title="Configure Question Gate",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        prompt = (self.prompt_in.value or "").strip()[:MAX_QUESTION_PROMPT]
        answers = normalize_question_answers(self.answers_in.value)

        if bool(prompt) != bool(answers):
            return await interaction.response.send_message(
                view=ui.err(
                    "Set both a question and at least one accepted answer — or leave both blank to clear."
                ),
                ephemeral=True,
            )

        get_verify_store(self.bot).update(
            self.guild_id,
            question_prompt=prompt,
            question_answers=answers,
        )
        await self.parent.renew(interaction, guild_id=self.guild_id)


class VerifyMediaModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "VerifySetupView"):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent
        cfg = get_verify_store(bot).get(guild_id)

        cur_hex = f"{cfg.accent_color:06X}" if cfg.accent_color is not None else None
        preset_hexes = {val for _, val in _COLOR_PRESETS if val != "default"}
        self._initial_hex = f"#{cur_hex}" if (cur_hex and cur_hex not in preset_hexes) else ""

        self.thumb_in = discord.ui.InputText(
            placeholder="https://... (leave blank to clear / use server icon)",
            value=cfg.thumbnail_url,
            max_length=MAX_URL_LENGTH,
            required=False,
        )
        self.banner_in = discord.ui.InputText(
            placeholder="https://... (leave blank to clear)",
            value=cfg.banner_url,
            max_length=MAX_URL_LENGTH,
            required=False,
        )
        self.banner_up = discord.ui.FileUpload(min_values=0, max_values=1, required=False)
        self.color_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(
                    label=lbl,
                    value=val,
                    default=(val == "default" and cur_hex is None) or (cur_hex == val),
                )
                for lbl, val in _COLOR_PRESETS
            ],
            required=False,
        )
        self.hex_in = discord.ui.InputText(
            placeholder="Optional custom hex e.g. #FF77AA (or 'clear')",
            value=self._initial_hex,
            max_length=24,
            required=False,
        )

        super().__init__(
            discord.ui.Label("Thumbnail URL", self.thumb_in),
            discord.ui.Label("Banner Image URL", self.banner_in),
            discord.ui.Label("Or Upload Banner Image", self.banner_up),
            discord.ui.Label("Accent Color Preset", self.color_in),
            discord.ui.Label("Custom Hex Override", self.hex_in),
            title="Panel Media & Accent Color",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw_thumb = (self.thumb_in.value or "").strip()
        up = self.banner_up.values or []
        if up:
            att = up[0]
            ctype = getattr(att, "content_type", None) or ""
            if ctype and not ctype.lower().startswith("image/"):
                return await interaction.response.send_message(
                    view=ui.err("Uploaded banner file must be an image."),
                    ephemeral=True,
                )
            raw_banner = getattr(att, "url", "") or ""
        else:
            raw_banner = (self.banner_in.value or "").strip()

        try:
            thumb_url = validate_http_url(raw_thumb)
        except ValueError as exc:
            return await interaction.response.send_message(
                view=ui.err(f"Invalid Thumbnail URL: {exc}"),
                ephemeral=True,
            )

        try:
            banner_url = validate_http_url(raw_banner)
        except ValueError as exc:
            return await interaction.response.send_message(
                view=ui.err(f"Invalid Banner URL: {exc}"),
                ephemeral=True,
            )

        raw_hex = (self.hex_in.value or "").strip()
        preset = self.color_in.value
        try:
            if raw_hex.lower() in ("clear", "reset", "default", "none"):
                accent_color = None
            elif raw_hex and (raw_hex != self._initial_hex or not preset):
                accent_color = parse_accent_color(raw_hex)
            elif preset == "default":
                accent_color = None
            elif preset:
                accent_color = int(preset, 16)
            elif raw_hex:
                accent_color = parse_accent_color(raw_hex)
            else:
                accent_color = None
        except ValueError as exc:
            return await interaction.response.send_message(
                view=ui.err(str(exc)),
                ephemeral=True,
            )

        get_verify_store(self.bot).update(
            self.guild_id,
            thumbnail_url=thumb_url,
            banner_url=banner_url,
            accent_color=accent_color,
        )
        await self.parent.renew(interaction, guild_id=self.guild_id)


class VerifyButtonModal(discord.ui.DesignerModal):
    def __init__(self, bot, *, guild_id: int, parent: "VerifySetupView"):
        self.bot = bot
        self.guild_id = guild_id
        self.parent = parent
        cfg = get_verify_store(bot).get(guild_id)

        self.label_in = discord.ui.InputText(
            placeholder="Verify Me",
            value=cfg.button_label,
            max_length=MAX_BUTTON_LABEL,
            required=False,
        )
        self.emoji_in = discord.ui.InputText(
            placeholder="Unicode (✅) or <:name:id> — blank for default icon",
            value=cfg.button_emoji,
            max_length=MAX_EMOJI_LENGTH,
            required=False,
        )
        self.style_in = discord.ui.RadioGroup(
            options=[
                discord.RadioGroupOption(label="Green (Success)", value="success", default=cfg.button_style == "success"),
                discord.RadioGroupOption(label="Blurple (Primary)", value="primary", default=cfg.button_style == "primary"),
                discord.RadioGroupOption(label="Gray (Secondary)", value="secondary", default=cfg.button_style == "secondary"),
                discord.RadioGroupOption(label="Red (Danger)", value="danger", default=cfg.button_style == "danger"),
            ]
        )

        super().__init__(
            discord.ui.Label("Button Label", self.label_in),
            discord.ui.Label("Button Emoji", self.emoji_in),
            discord.ui.Label("Button Style", self.style_in),
            title="Customize Verify Button",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        raw_emoji = (self.emoji_in.value or "").strip()
        if raw_emoji and parse_safe_emoji(raw_emoji) is None:
            return await interaction.response.send_message(
                view=ui.err("Invalid emoji — use a standard Unicode emoji (e.g. `✅`) or custom `<:name:id>`."),
                ephemeral=True,
            )

        try:
            style = validate_button_style(self.style_in.value)
        except ValueError as exc:
            return await interaction.response.send_message(
                view=ui.err(str(exc)),
                ephemeral=True,
            )

        label = clamp_button_label(self.label_in.value)
        get_verify_store(self.bot).update(
            self.guild_id,
            button_label=label,
            button_emoji=raw_emoji,
            button_style=style,
        )
        await self.parent.renew(interaction, guild_id=self.guild_id)


class VerifyGateView(ui.PersistentView):
    """Public persistent CV2 verification gate panel."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_verify_store(self.bot).get(guild_id)
        guild = self.bot.get_guild(guild_id) if guild_id else None

        if cfg.lockdown:
            title_md = f"### {emoji.get('lock')} {cfg.title} — Verification Locked"
            body_md = f"**{emoji.get('warn')} Verification Lockdown Active**\n{cfg.lockdown_message}"
            head_text = discord.ui.TextDisplay(f"{title_md}\n{body_md}")
        else:
            title_md = f"### {emoji.get('mod')} {cfg.title}"
            desc_md = cfg.description.strip()
            head_text = discord.ui.TextDisplay(f"{title_md}\n{desc_md}" if desc_md else title_md)

        thumb_url: str | None = None
        if is_http_url(cfg.thumbnail_url):
            thumb_url = cfg.thumbnail_url
        elif guild and guild.icon:
            thumb_url = guild.icon.url

        items: list[discord.ui.ViewItem] = []
        if thumb_url:
            items.append(discord.ui.Section(head_text, accessory=discord.ui.Thumbnail(thumb_url)))
        else:
            items.append(head_text)

        if is_http_url(cfg.banner_url):
            items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(cfg.banner_url)))

        if cfg.lockdown:
            btn = discord.ui.Button(
                label="Verification Locked",
                emoji=emoji.obj("lock"),
                style=discord.ButtonStyle.danger,
                custom_id="aiko:verify:go",
            )
            footer = f"-# Lockdown active · Mode: {_MODE_LABELS.get(cfg.mode, cfg.mode)} · {cfg.verified_count:,} verified"
            color = ui.RED
        else:
            btn_emoji = parse_safe_emoji(cfg.button_emoji) if cfg.button_emoji else emoji.obj("ok")
            btn = discord.ui.Button(
                label=clamp_button_label(cfg.button_label),
                emoji=btn_emoji,
                style=VALID_BUTTON_STYLES.get(cfg.button_style, discord.ButtonStyle.success),
                custom_id="aiko:verify:go",
            )
            footer = f"-# Mode: {_MODE_LABELS.get(cfg.mode, cfg.mode)} · {cfg.verified_count:,} verified"
            color = cfg.resolved_accent()

        btn.callback = self._on_verify

        items.extend(
            [
                discord.ui.Separator(),
                discord.ui.ActionRow(btn),
                discord.ui.TextDisplay(footer),
            ]
        )

        self.add_item(discord.ui.Container(*items, color=color))

    async def _on_verify(self, interaction: discord.Interaction) -> None:
        guild_id = interaction.guild.id if interaction.guild else interaction.guild_id
        cfg = get_verify_store(self.bot).get(guild_id)
        if not await _run_prechecks(self.bot, interaction, cfg):
            return
        if cfg.mode == "rules":
            await interaction.response.send_modal(RulesAgreeModal(self.bot, cfg))
        elif cfg.mode == "code":
            await interaction.response.send_modal(MathVerifyModal(self.bot, cfg))
        elif cfg.mode == "question":
            if not cfg.has_question():
                return await interaction.response.send_message(
                    view=ui.err("Verification question isn't configured yet — ask staff to set one."),
                    ephemeral=True,
                )
            await interaction.response.send_modal(QuestionVerifyModal(self.bot, cfg))
        else:
            await _grant_verified(self.bot, interaction, cfg, skip_prechecks=True)


class VerifySetupView(ui.PersistentView):
    """Interactive CV2 setup dashboard for the Verification Gate."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        cfg = get_verify_store(self.bot).get(guild_id)

        v_role = f"<@&{cfg.verified_role_id}>" if cfg.verified_role_id else "*not set*"
        u_role = f"<@&{cfg.unverified_role_id}>" if cfg.unverified_role_id else "*none*"
        log_ch = f"<#{cfg.log_channel_id}>" if cfg.log_channel_id else "*off*"
        color_str = f"`#{cfg.accent_color:06X}`" if cfg.accent_color is not None else "`Default`"
        media_bits: list[str] = []
        if is_http_url(cfg.banner_url):
            media_bits.append("Banner")
        if is_http_url(cfg.thumbnail_url):
            media_bits.append("Thumbnail")
        media_str = ", ".join(media_bits) if media_bits else "*none*"
        btn_desc = f"`{cfg.button_label}` (`{cfg.button_style}`)"

        gate_bits: list[str] = []
        if cfg.min_account_age_days > 0:
            gate_bits.append(f"Account ≥ {cfg.min_account_age_days}d")
        if cfg.min_join_age_minutes > 0:
            gate_bits.append(f"Join ≥ {cfg.min_join_age_minutes}m")
        if cfg.verify_cooldown_seconds > 0:
            gate_bits.append(f"Cooldown {cfg.verify_cooldown_seconds}s")
        if cfg.has_question():
            ans_count = len(cfg.question_answers)
            gate_bits.append(f"Question ({ans_count} {'answer' if ans_count == 1 else 'answers'})")
        elif cfg.mode == "question":
            gate_bits.append("Question *not set*")
        gates_str = " · ".join(gate_bits) if gate_bits else "*none*"

        lock_str = f"{emoji.get('lock')} **ON**" if cfg.lockdown else "Off"
        stats_str = (
            f"{cfg.attempts:,} attempts · {cfg.successes:,} passed · "
            f"{cfg.failures:,} failed · {cfg.verified_count:,} verified"
        )

        v_sel = discord.ui.RoleSelect(placeholder="Select Verified role (granted)...", custom_id="aiko:verify:vrole")
        v_sel.callback = self._on_vrole

        u_sel = discord.ui.RoleSelect(placeholder="Optional Unverified role (removed)...", custom_id="aiko:verify:urole")
        u_sel.callback = self._on_urole

        l_sel = discord.ui.ChannelSelect(
            placeholder="Optional Verification log channel...",
            channel_types=[discord.ChannelType.text],
            custom_id="aiko:verify:logch",
        )
        l_sel.callback = self._on_logch

        edit_btn = discord.ui.Button(
            label="Text & Mode",
            emoji=emoji.obj("edit"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:verify:edit",
        )
        edit_btn.callback = self._on_edit

        media_btn = discord.ui.Button(
            label="Media & Color",
            emoji=emoji.obj("media"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:verify:media",
        )
        media_btn.callback = self._on_media

        button_btn = discord.ui.Button(
            label="Button",
            emoji=emoji.obj("settings"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:verify:button",
        )
        button_btn.callback = self._on_button

        preview_btn = discord.ui.Button(
            label="Preview",
            emoji=emoji.obj("overview"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:verify:preview",
        )
        preview_btn.callback = self._on_preview

        safety_btn = discord.ui.Button(
            label="Gates & Safety",
            emoji=emoji.obj("shield"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:verify:safety",
        )
        safety_btn.callback = self._on_safety

        question_btn = discord.ui.Button(
            label="Question",
            emoji=emoji.obj("help"),
            style=discord.ButtonStyle.secondary,
            custom_id="aiko:verify:question",
        )
        question_btn.callback = self._on_question

        lockdown_btn = discord.ui.Button(
            label="Lockdown: ON" if cfg.lockdown else "Lockdown: Off",
            emoji=emoji.obj("unlock" if cfg.lockdown else "lock"),
            style=discord.ButtonStyle.danger if cfg.lockdown else discord.ButtonStyle.secondary,
            custom_id="aiko:verify:lockdown",
        )
        lockdown_btn.callback = self._on_lockdown

        post_btn = discord.ui.Button(
            label="Post Gate Panel",
            emoji=emoji.obj("send"),
            style=discord.ButtonStyle.success,
            custom_id="aiko:verify:post",
            disabled=cfg.verified_role_id is None,
        )
        post_btn.callback = self._on_post

        self.add_item(
            discord.ui.Container(
                discord.ui.Section(
                    discord.ui.TextDisplay(
                        f"### {emoji.get('mod')} Verification Gate Setup\n"
                        f"**Verified Role** {v_role} · **Remove Role** {u_role}\n"
                        f"**Mode** `{cfg.mode}` · **Log Channel** {log_ch}\n"
                        f"**Button** {btn_desc} · **Accent** {color_str} · **Media** {media_str}\n"
                        f"**Gates** {gates_str} · **Lockdown** {lock_str}\n"
                        f"**Stats** {stats_str}"
                    ),
                    accessory=post_btn,
                ),
                discord.ui.Separator(),
                discord.ui.ActionRow(v_sel),
                discord.ui.ActionRow(u_sel),
                discord.ui.ActionRow(l_sel),
                discord.ui.ActionRow(edit_btn, media_btn, button_btn, preview_btn),
                discord.ui.ActionRow(safety_btn, question_btn, lockdown_btn),
                color=ui.RED if cfg.lockdown else cfg.resolved_accent(),
            )
        )

    async def _on_vrole(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_verify_store(self.bot).update(interaction.guild_id, verified_role_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_urole(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_verify_store(self.bot).update(interaction.guild_id, unverified_role_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_logch(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        vals = interaction.data.get("values") or []
        if vals:
            get_verify_store(self.bot).update(interaction.guild_id, log_channel_id=int(vals[0]))
            await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_edit(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            VerifyCopyModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )

    async def _on_media(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            VerifyMediaModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )

    async def _on_button(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            VerifyButtonModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )

    async def _on_safety(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            VerifySafetyModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )

    async def _on_question(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_modal(
            VerifyQuestionModal(self.bot, guild_id=interaction.guild_id, parent=self)
        )

    async def _on_lockdown(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        store = get_verify_store(self.bot)
        cfg = store.get(interaction.guild_id)
        store.update(interaction.guild_id, lockdown=not cfg.lockdown)
        await self.renew(interaction, guild_id=interaction.guild_id)
        await _refresh_guild_gate_panels(self.bot, interaction.guild_id)

    async def _on_preview(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        await interaction.response.send_message(
            view=VerifyGateView(self.bot, guild_id=interaction.guild_id),
            ephemeral=True,
        )

    async def _on_post(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            return await interaction.response.send_message(view=ui.err("Cannot post panel here."), ephemeral=True)
        panel = VerifyGateView(self.bot, guild_id=interaction.guild_id)
        msg = await interaction.channel.send(view=panel)
        panel.track(msg)
        await interaction.response.send_message(view=ui.ok("Verification gate posted!"), ephemeral=True)
