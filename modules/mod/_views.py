import asyncio
import io
import random
import string
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import discord

from core import emoji, ui
from modules.logs._store import get_log_store
from modules.mod._store import ModCase, get_mod_store

ACTION_STYLE: dict[str, tuple[str, int]] = {
    "ban": ("Ban", ui.RED),
    "unban": ("Unban", ui.GREEN),
    "kick": ("Kick", ui.YELLOW),
    "timeout": ("Timeout", ui.YELLOW),
    "untimeout": ("Untimeout", ui.GREEN),
    "warn": ("Warn", ui.YELLOW),
    "purge": ("Purge", ui.ACCENT),
    "slowmode": ("Slowmode", ui.ACCENT),
    "lock": ("Lock", ui.RED),
    "unlock": ("Unlock", ui.GREEN),
}

_DM_VERB: dict[str, str] = {
    "ban": "You have been **banned** from",
    "kick": "You have been **kicked** from",
    "timeout": "You have been **timed out** in",
    "untimeout": "Your **timeout was removed** in",
    "warn": "You have been **warned** in",
}

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
_MAX_ATTACH_BYTES = 8 * 1024 * 1024


@dataclass(slots=True)
class ProofAttachment:
    filename: str
    data: bytes
    is_image: bool
    size: int

    def to_file(self) -> discord.File:
        return discord.File(io.BytesIO(self.data), filename=self.filename)


def _is_image(att: discord.Attachment) -> bool:
    if att.content_type and att.content_type.startswith("image/"):
        return True
    return att.filename.lower().endswith(_IMAGE_EXTS)


async def extract_prefix_attachments(
    message: discord.Message | None,
    extra: discord.Attachment | None = None,
) -> list[ProofAttachment]:
    """Download attachments from a prefix message and/or slash proof option."""
    raw: list[discord.Attachment] = []
    if extra is not None:
        raw.append(extra)
    if message and message.attachments:
        seen = {a.id for a in raw}
        raw.extend(a for a in message.attachments if a.id not in seen)

    items: list[ProofAttachment] = []
    for idx, att in enumerate(raw[:4]):
        if att.size > _MAX_ATTACH_BYTES:
            continue
        try:
            data = await att.read()
        except discord.HTTPException:
            continue
        safe_name = f"proof_{idx}_{att.filename.replace(' ', '_')}"
        items.append(ProofAttachment(safe_name, data, _is_image(att), att.size))

    return items


def _fmt_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _build_proof_container(
    *,
    color: int,
    footer: str,
    attachments: list[ProofAttachment] | None = None,
    proof_url: str | None = None,
) -> discord.ui.Container | None:
    """Build a CV2 proof container with native MediaGallery for images and File blocks for docs."""
    items: list[discord.ui.ViewItem] = [
        discord.ui.TextDisplay(f"### {emoji.get('proof')} Attached Proof")
    ]

    if attachments:
        gallery = [
            discord.MediaGalleryItem(f"attachment://{a.filename}")
            for a in attachments
            if a.is_image
        ]
        file_blocks = [
            discord.ui.File(f"attachment://{a.filename}")
            for a in attachments
            if not a.is_image
        ]
        if gallery:
            items.append(discord.ui.MediaGallery(*gallery[:10]))
        items.extend(file_blocks)
        items.append(discord.ui.TextDisplay(f"-# {footer}"))
        return discord.ui.Container(*items, color=color)

    if proof_url:
        if proof_url.split("?")[0].lower().endswith(_IMAGE_EXTS):
            items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(proof_url)))
        else:
            items.append(discord.ui.TextDisplay(f"[Open attachment]({proof_url})"))
        items.append(discord.ui.TextDisplay(f"-# {footer}"))
        return discord.ui.Container(*items, color=color)

    return None


def build_dm_view(
    guild: discord.Guild,
    *,
    action: str,
    moderator: discord.abc.User,
    reason: str,
    duration: str | None = None,
    attachments: list[ProofAttachment] | None = None,
) -> discord.ui.DesignerView:
    """Build a clean CV2 notice (with optional MediaGallery proof container) for target DMs."""
    label, color = ACTION_STYLE.get(action, (action.title(), ui.ACCENT))
    verb = _DM_VERB.get(action, f"Moderation action (**{action}**) in")
    ts = int(datetime.now(UTC).timestamp())
    icon = emoji.get(action, "")
    heading = f"{icon} {label} · {guild.name}".strip()

    header = discord.ui.TextDisplay(f"### {heading}\n{verb} **{guild.name}**.")
    top: discord.ui.ViewItem = (
        discord.ui.Section(header, accessory=discord.ui.Thumbnail(guild.icon.url))
        if guild.icon
        else header
    )

    detail_lines = [
        f"**Moderator** {moderator.display_name} (`@{moderator.name}`)",
        f"**Date** <t:{ts}:F>",
    ]
    if duration:
        detail_lines.append(f"**Duration** `{duration}`")
    detail_lines.append(f"**Reason** {reason}")

    containers: list[discord.ui.ViewItem] = [
        discord.ui.Container(
            top,
            discord.ui.Separator(),
            discord.ui.TextDisplay("\n".join(detail_lines)),
            color=color,
        )
    ]

    if attachments:
        proof = _build_proof_container(
            color=color,
            footer=f"{len(attachments)} attachment(s)",
            attachments=attachments,
        )
        if proof:
            containers.append(proof)

    return discord.ui.DesignerView(*containers)


async def notify_target_dm(
    target: discord.abc.User,
    guild: discord.Guild,
    *,
    action: str,
    moderator: discord.abc.User,
    reason: str,
    duration: str | None = None,
    attachments: list[ProofAttachment] | None = None,
    timeout_seconds: float = 1.5,
) -> bool:
    """Best-effort CV2 DM notification with a strict timeout so emergency bans stay fast."""
    if getattr(target, "bot", False):
        return False

    view = build_dm_view(
        guild,
        action=action,
        moderator=moderator,
        reason=reason,
        duration=duration,
        attachments=attachments,
    )
    files = [a.to_file() for a in attachments] if attachments else []
    try:
        await asyncio.wait_for(
            target.send(view=view, files=files),
            timeout=timeout_seconds,
        )
        return True
    except (TimeoutError, discord.HTTPException):
        return False


def build_case_view(
    bot,
    guild: discord.Guild,
    case: ModCase,
    *,
    include_jump: bool = False,
    attachments: list[ProofAttachment] | None = None,
    dm_sent: bool | None = None,
) -> discord.ui.DesignerView:
    """Build a multi-container CV2 case card (Case + Target profile, plus Proof MediaGallery)."""
    label, color = ACTION_STYLE.get(case.action, (case.action.title(), ui.ACCENT))
    icon = emoji.get(case.action, "")
    title = f"{icon} {label} · Case #{case.case_id}".strip()

    mod = guild.get_member(case.mod_id) or bot.get_user(case.mod_id)
    target = (
        (guild.get_member(case.target_id) or bot.get_user(case.target_id))
        if case.target_id
        else None
    )

    if target:
        created = discord.utils.format_dt(target.created_at, style="D")
        top_text = discord.ui.TextDisplay(
            f"### {title}\n"
            f"**Target** {target.mention} (`@{target.name}`)\n"
            f"-# ID `{target.id}` · Created {created}"
        )
        top: discord.ui.ViewItem = discord.ui.Section(
            top_text,
            accessory=discord.ui.Thumbnail(target.display_avatar.url),
        )
    elif case.target_id:
        top = discord.ui.TextDisplay(
            f"### {title}\n**Target** <@{case.target_id}> (`{case.target_id}`)"
        )
    else:
        top = discord.ui.TextDisplay(f"### {title}\n**Target** Channel action")

    mod_text = f"{mod.mention} (`{mod.id}`)" if mod else f"<@{case.mod_id}> (`{case.mod_id}`)"
    body_lines = [
        f"**Moderator** {mod_text}",
        f"**Date** <t:{case.created_at}:F>",
    ]
    if case.duration:
        body_lines.append(f"**Duration** `{case.duration}`")
    if case.channel_id:
        body_lines.append(f"**Channel** <#{case.channel_id}>")
    body_lines.append(f"**Reason** {case.reason}")

    if include_jump and case.log_channel_id and case.log_message_id:
        url = f"https://discord.com/channels/{case.guild_id}/{case.log_channel_id}/{case.log_message_id}"
        body_lines.append(f"[Jump to mod log]({url})")

    footer_parts = [f"Case #{case.case_id}"]
    if dm_sent is not None:
        footer_parts.append("DM sent" if dm_sent else "DM unavailable")
    body_lines.append(f"-# {' · '.join(footer_parts)}")

    containers: list[discord.ui.ViewItem] = [
        discord.ui.Container(
            top,
            discord.ui.Separator(),
            discord.ui.TextDisplay("\n".join(body_lines)),
            color=color,
        )
    ]

    proof = _build_proof_container(
        color=color,
        footer=(
            f"Case #{case.case_id} · {len(attachments)} attachment(s)"
            if attachments
            else f"Case #{case.case_id}"
        ),
        attachments=attachments,
        proof_url=None if attachments else case.proof_url,
    )
    if proof:
        containers.append(proof)

    return discord.ui.DesignerView(*containers)


async def dispatch_case_log(
    bot,
    guild: discord.Guild,
    case: ModCase,
    *,
    attachments: list[ProofAttachment] | None = None,
    dm_sent: bool | None = None,
) -> None:
    """Post multi-container CV2 case card to dedicated /modlog channel (or fallback to /logs)."""
    store = get_mod_store(bot)
    ch_id = store.get_modlog_channel(guild.id)

    if not ch_id:
        log_cfg = get_log_store(bot).get(guild.id)
        if log_cfg.channel_id and "mod" in log_cfg.enabled:
            ch_id = log_cfg.channel_id

    if not ch_id:
        return

    channel = guild.get_channel(ch_id)
    if not isinstance(channel, discord.TextChannel):
        return

    view = build_case_view(bot, guild, case, attachments=attachments, dm_sent=dm_sent)
    files = [a.to_file() for a in attachments] if attachments else []
    try:
        msg = await channel.send(view=view, files=files)
        saved_url = msg.attachments[0].url if msg.attachments else case.proof_url
        store.set_case_log_message(guild.id, case.case_id, channel.id, msg.id, proof_url=saved_url)
    except discord.HTTPException:
        pass


async def refresh_case_log(bot, guild: discord.Guild, case: ModCase) -> None:
    """Update the original mod-log message when a case reason is edited."""
    if not (case.log_channel_id and case.log_message_id):
        return
    channel = guild.get_channel(case.log_channel_id)
    if not isinstance(channel, discord.TextChannel):
        return
    try:
        msg = await channel.fetch_message(case.log_message_id)
        await msg.edit(view=build_case_view(bot, guild, case))
    except discord.HTTPException:
        pass


class ModLogSetupView(ui.PersistentView):
    """Interactive Components V2 setup panel for the dedicated mod-log channel."""

    def build(self) -> None:
        guild_id = self.state.get("guild_id")
        ch_id = get_mod_store(self.bot).get_modlog_channel(guild_id)
        ch_text = f"<#{ch_id}>" if ch_id else "*not set (falls back to `/logs`)*"

        select = discord.ui.Select(
            select_type=discord.ComponentType.channel_select,
            channel_types=[discord.ChannelType.text],
            placeholder="Select mod-log channel...",
            custom_id="aiko:modlog:channel",
        )
        disable_btn = discord.ui.Button(
            label="Disable",
            style=discord.ButtonStyle.danger,
            custom_id="aiko:modlog:disable",
            disabled=(ch_id is None),
        )
        select.callback = self._on_select
        disable_btn.callback = self._on_disable

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('mod')} Mod Log\n"
                    f"**Channel** {ch_text}\n"
                    f"-# Every ban, kick, timeout, warn, and purge logs here with full profiles & proof"
                ),
                discord.ui.ActionRow(select),
                discord.ui.ActionRow(disable_btn),
                color=ui.ACCENT,
            )
        )

    async def _on_select(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        values = interaction.data.get("values", []) if interaction.data else []
        ch_id = int(values[0]) if values else None
        get_mod_store(self.bot).set_modlog_channel(interaction.guild_id, ch_id)
        await self.renew(interaction, guild_id=interaction.guild_id)

    async def _on_disable(self, interaction: discord.Interaction) -> None:
        if not await self.require_perm(interaction, "manage_guild"):
            return
        get_mod_store(self.bot).set_modlog_channel(interaction.guild_id, None)
        await self.renew(interaction, guild_id=interaction.guild_id)


_CHALLENGE_SLOTS = (
    ("shield", "Shield"),
    ("ban", "Ban"),
    ("ping", "Zap"),
    ("star", "Star"),
    ("bell", "Bell"),
    ("snipe", "Eyes"),
    ("party", "Party"),
    ("tickets", "Ticket"),
)


class BanCodeModal(discord.ui.DesignerModal):
    def __init__(
        self,
        code: str,
        target_label: str,
        on_confirm: Callable[[discord.Interaction], Awaitable[None]],
    ):
        super().__init__(title="Confirm Ban")
        self.expected = code
        self.on_confirm = on_confirm
        self.code_input = discord.ui.InputText(
            placeholder=f"Type {code}",
            max_length=12,
        )
        self.add_item(
            discord.ui.Label(
                f"Enter code: {code}",
                self.code_input,
                description=f"Confirm banning {target_label}",
            )
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        entered = (self.code_input.value or "").strip().upper()
        if entered != self.expected:
            return await interaction.response.edit_message(
                view=ui.warn(f"Wrong code (`{entered or 'empty'}` != `{self.expected}`) — ban cancelled.")
            )
        await self.on_confirm(interaction)


class BanConfirmView(discord.ui.DesignerView):
    """Randomized human-verification challenge before executing a ban."""

    def __init__(
        self,
        *,
        author_id: int,
        target: discord.Member,
        reason: str,
        on_confirm: Callable[[discord.Interaction], Awaitable[None]],
        challenge_kind: str | None = None,
    ):
        super().__init__(timeout=45)
        self.author_id = author_id
        self.target = target
        self.reason = reason
        self.on_confirm = on_confirm
        self.done = False
        self.source_message: discord.Message | None = None

        kind = challenge_kind or random.choice(("emoji", "math", "code"))
        self._build_challenge(kind)

    def _build_challenge(self, kind: str) -> None:
        cancel_btn = discord.ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        cancel_btn.callback = self._on_cancel

        if kind == "emoji":
            picked = random.sample(_CHALLENGE_SLOTS, 4)
            ans_key, ans_name = picked[0]
            random.shuffle(picked)
            prompt = f"Click **{emoji.get(ans_key, ans_name)} {ans_name}** to confirm banning {self.target.mention}."
            buttons = []
            for key, label in picked:
                em = emoji.obj(key)
                btn = discord.ui.Button(
                    label=None if em else label,
                    emoji=em,
                    style=discord.ButtonStyle.secondary,
                )
                btn.callback = self._make_choice_cb(key == ans_key)
                buttons.append(btn)
            rows = [discord.ui.ActionRow(*buttons), discord.ui.ActionRow(cancel_btn)]

        elif kind == "math":
            a, b = random.randint(2, 12), random.randint(2, 12)
            answer = a + b
            decoys = set()
            while len(decoys) < 3:
                cand = answer + random.choice((-4, -3, -2, -1, 1, 2, 3, 4))
                if cand > 0 and cand != answer:
                    decoys.add(cand)
            choices = [answer, *decoys]
            random.shuffle(choices)
            prompt = f"Solve **`{a} + {b}`** to confirm banning {self.target.mention}."
            buttons = []
            for num in choices:
                btn = discord.ui.Button(label=str(num), style=discord.ButtonStyle.secondary)
                btn.callback = self._make_choice_cb(num == answer)
                buttons.append(btn)
            rows = [discord.ui.ActionRow(*buttons), discord.ui.ActionRow(cancel_btn)]

        else:  # code modal
            code = "".join(random.choices(string.ascii_uppercase + string.digits, k=4))
            prompt = f"Click **Verify & Ban** and type **`{code}`** to ban {self.target.mention}."
            verify_btn = discord.ui.Button(label="Verify & Ban", style=discord.ButtonStyle.danger)

            async def _open_modal(interaction: discord.Interaction) -> None:
                if not await self._guard(interaction):
                    return
                await interaction.response.send_modal(
                    BanCodeModal(code, str(self.target), self._finish_confirm)
                )

            verify_btn.callback = _open_modal
            rows = [discord.ui.ActionRow(verify_btn, cancel_btn)]

        self.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay(
                    f"### {emoji.get('ban')} Confirm Ban\n"
                    f"Are you sure you want to ban {self.target.mention} (`{self.target}`)?\n"
                    f"**Reason** {self.reason}\n"
                    f"{prompt}\n"
                    f"-# Expires in 45s · Use fban to skip confirmation"
                ),
                *rows,
                color=ui.RED,
            )
        )

    async def _guard(self, interaction: discord.Interaction) -> bool:
        if interaction.user and interaction.user.id == self.author_id:
            return True
        await interaction.response.send_message(
            view=ui.err("Only the moderator who ran this command can confirm."),
            ephemeral=True,
        )
        return False

    async def _finish_confirm(self, interaction: discord.Interaction) -> None:
        if self.done:
            return
        self.done = True
        self.stop()
        await self.on_confirm(interaction)

    def _make_choice_cb(self, is_correct: bool):
        async def _cb(interaction: discord.Interaction) -> None:
            if not await self._guard(interaction):
                return
            if self.done:
                return
            if not is_correct:
                self.done = True
                self.stop()
                return await interaction.response.edit_message(
                    view=ui.warn("Wrong choice — ban cancelled.")
                )
            await self._finish_confirm(interaction)

        return _cb

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        if not await self._guard(interaction):
            return
        self.done = True
        self.stop()
        await interaction.response.edit_message(view=ui.warn("Ban cancelled."))

    async def on_timeout(self) -> None:
        if self.done or not self.source_message:
            return
        self.done = True
        try:
            await self.source_message.edit(view=ui.warn("Ban cancelled (timed out)."))
        except discord.HTTPException:
            pass
