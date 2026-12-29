import discord
from discord.ext import bridge, commands

from core import emoji, ui
from modules.embed._store import (
    MAX_IMPORT_BYTES,
    STARTER_TEMPLATES,
    EmbedDraft,
    get_embed_sessions,
    get_embed_store,
    get_starter_template,
    import_embed_json,
    parse_message_link,
)
from modules.embed._views import (
    ImportJsonModal,
    build_export_payload,
    build_studio_response,
    draft_from_discord_message,
    send_embed_to_channel,
)


async def _autocomplete_saved(ctx: discord.AutocompleteContext) -> list[str]:
    guild = ctx.interaction.guild if ctx.interaction else None
    if not guild:
        return []
    q = (ctx.value or "").strip().casefold()
    saved = get_embed_store(ctx.bot).list_saved(guild.id, limit=50)
    names = [s.display_name for s in saved if not q or q in s.display_name.casefold()]
    return names[:25]


async def _autocomplete_template_or_saved(ctx: discord.AutocompleteContext) -> list[str]:
    q = (ctx.value or "").strip().casefold()
    choices: list[str] = list(STARTER_TEMPLATES.keys())
    guild = ctx.interaction.guild if ctx.interaction else None
    if guild:
        for s in get_embed_store(ctx.bot).list_saved(guild.id, limit=25):
            if s.display_name not in choices:
                choices.append(s.display_name)
    return [c for c in choices if not q or q in c.casefold()][:25]


class EmbedBuilder(commands.Cog):
    category = "Embed Builder"

    def __init__(self, bot):
        self.bot = bot
        get_embed_store(bot)
        get_embed_sessions(bot)

    async def _open_create(
        self,
        ctx: bridge.BridgeContext,
        template: str | None = None,
        channel: discord.TextChannel | None = None,
    ):
        target = channel or ctx.channel
        draft = EmbedDraft()
        active_name = ""
        note = "Pick a template or click **Text & Color** to get started."

        if template:
            saved = get_embed_store(self.bot).get(ctx.guild.id, template)
            if saved is not None:
                draft = saved.draft.clone()
                active_name = saved.display_name
                note = f"Loaded saved embed `{saved.display_name}`."
            else:
                starter = get_starter_template(template)
                if starter is not None:
                    draft = starter.draft.clone()
                    note = f"Loaded starter template `{starter.label}`."
                else:
                    return await ctx.respond(
                        view=ui.err(
                            f"No saved embed or starter template named `{template}`.\n"
                            f"-# Starter templates: {', '.join(f'`{k}`' for k in STARTER_TEMPLATES)}"
                        ),
                        ephemeral=True,
                    )

        sess = get_embed_sessions(self.bot).create(
            guild_id=ctx.guild.id,
            owner_id=ctx.author.id,
            channel_id=target.id,
            draft=draft,
            active_template_name=active_name,
            status_note=note,
        )
        payload = build_studio_response(
            self.bot,
            sess,
            user=ctx.author,
            guild=ctx.guild,
            channel=target,
        )
        await ctx.respond(**payload, ephemeral=True)

    @bridge.bridge_group(
        name="embed",
        aliases=["eb", "embedbuilder", "builder"],
        description="Build, preview, save, send, and edit classic embeds & CV2 panels.",
        invoke_without_command=True,
        default_member_permissions=discord.Permissions(manage_guild=True),
    )
    @bridge.bridge_option(
        "template",
        str,
        description="Optional starter template or saved embed to preload",
        required=False,
        default=None,
        autocomplete=_autocomplete_template_or_saved,
    )
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Target channel to send into (defaults to current channel)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed(
        self,
        ctx: bridge.BridgeContext,
        template: str | None = None,
        channel: discord.TextChannel | None = None,
    ):
        await self._open_create(ctx, template=template, channel=channel)

    @embed.command(
        name="create",
        aliases=["new", "studio"],
        description="Open the guided live-preview Embed Studio.",
    )
    @bridge.bridge_option(
        "template",
        str,
        description="Optional starter template or saved embed to preload",
        required=False,
        default=None,
        autocomplete=_autocomplete_template_or_saved,
    )
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Target channel to send into (defaults to current channel)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed_create(
        self,
        ctx: bridge.BridgeContext,
        template: str | None = None,
        channel: discord.TextChannel | None = None,
    ):
        await self._open_create(ctx, template=template, channel=channel)

    @embed.command(
        name="send",
        aliases=["post"],
        description="Send a saved embed directly to a channel.",
    )
    @bridge.bridge_option(
        "name",
        str,
        description="Name of the saved embed to send",
        required=True,
        autocomplete=_autocomplete_saved,
    )
    @bridge.bridge_option(
        "channel",
        discord.TextChannel,
        description="Destination channel (defaults to current channel)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed_send(
        self,
        ctx: bridge.BridgeContext,
        name: str,
        channel: discord.TextChannel | None = None,
    ):
        store = get_embed_store(self.bot)
        saved = store.get(ctx.guild.id, name)
        if not saved:
            return await ctx.respond(
                view=ui.err(f"Saved embed `{name}` not found. Run `/embed list` to see saved embeds."),
                ephemeral=True,
            )

        target = channel or ctx.channel
        if not isinstance(target, (discord.TextChannel, discord.Thread)):
            return await ctx.respond(
                view=ui.err("Please choose a valid text channel."),
                ephemeral=True,
            )

        try:
            msg = await send_embed_to_channel(
                target,
                saved.draft,
                user=ctx.author,
                guild=ctx.guild,
            )
        except (ValueError, discord.HTTPException) as exc:
            return await ctx.respond(
                view=ui.err(f"Couldn't send `{saved.display_name}`: {exc}"),
                ephemeral=True,
            )

        store.record_sent(
            ctx.guild.id,
            target.id,
            msg.id,
            saved.draft,
            template_name=saved.display_name,
            user_id=ctx.author.id,
        )
        jump = discord.ui.Button(label="Jump to Message", style=discord.ButtonStyle.link, url=msg.jump_url)
        await ctx.respond(
            view=ui.card(
                f"{emoji.get('ok')} Sent `{saved.display_name}`",
                f"Posted to {target.mention} (`{msg.id}`).",
                color=ui.GREEN,
                actions=[jump],
            ),
            ephemeral=True,
        )

    @embed.command(
        name="edit",
        description="Pick a recently sent embed (or pass a message link) to edit in-place.",
    )
    @bridge.bridge_option(
        "message_link",
        str,
        description="Optional Discord message link fallback (omit to pick from recent sent embeds)",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed_edit(
        self,
        ctx: bridge.BridgeContext,
        message_link: str | None = None,
    ):
        store = get_embed_store(self.bot)

        if message_link:
            parsed = parse_message_link(message_link)
            if parsed is None:
                return await ctx.respond(
                    view=ui.err("Invalid message link — right-click an Aiko message and choose **Copy Message Link**."),
                    ephemeral=True,
                )
            g_id, ch_id, msg_id = parsed
            if g_id != ctx.guild.id:
                return await ctx.respond(
                    view=ui.err("That message link belongs to another server."),
                    ephemeral=True,
                )
            rec = store.get_sent(ctx.guild.id, msg_id)
            if rec is not None:
                draft = rec.draft.clone()
                tpl_name = rec.template_name
                target_ch = ctx.guild.get_channel(rec.channel_id) or ctx.channel
            else:
                target_ch = ctx.guild.get_channel(ch_id)
                if not isinstance(target_ch, (discord.TextChannel, discord.Thread)):
                    return await ctx.respond(
                        view=ui.err("Couldn't access that channel in this server."),
                        ephemeral=True,
                    )
                try:
                    msg = await target_ch.fetch_message(msg_id)
                except discord.HTTPException as exc:
                    return await ctx.respond(
                        view=ui.err(f"Couldn't fetch that message (`{exc.status}`)."),
                        ephemeral=True,
                    )
                if self.bot.user and msg.author.id != self.bot.user.id:
                    return await ctx.respond(
                        view=ui.err("Discord only allows Aiko to edit messages that Aiko sent."),
                        ephemeral=True,
                    )
                draft = draft_from_discord_message(msg)
                tpl_name = ""

            sess = get_embed_sessions(self.bot).create(
                guild_id=ctx.guild.id,
                owner_id=ctx.author.id,
                channel_id=target_ch.id,
                draft=draft,
                editing_channel_id=target_ch.id,
                editing_message_id=msg_id,
                active_template_name=tpl_name,
                status_note=f"Editing message `{msg_id}` in-place.",
            )
            payload = build_studio_response(
                self.bot,
                sess,
                user=ctx.author,
                guild=ctx.guild,
                channel=target_ch,
            )
            return await ctx.respond(**payload, ephemeral=True)

        recent = store.list_sent(ctx.guild.id, limit=20)
        if not recent:
            return await ctx.respond(
                view=ui.warn(
                    "No tracked bot embeds in this server yet.\n"
                    "-# Send one with `/embed create`, or pass a message link: `/embed edit <message_link>`."
                ),
                ephemeral=True,
            )

        latest = recent[0]
        target_ch = ctx.guild.get_channel(latest.channel_id) or ctx.channel
        sess = get_embed_sessions(self.bot).create(
            guild_id=ctx.guild.id,
            owner_id=ctx.author.id,
            channel_id=latest.channel_id,
            draft=latest.draft.clone(),
            editing_channel_id=latest.channel_id,
            editing_message_id=latest.message_id,
            active_template_name=latest.template_name,
            status_note=f"Loaded most recent sent message (`{latest.message_id}`). Pick another below or edit directly!",
        )
        sess.tab = "manage" if len(recent) > 1 else "main"
        payload = build_studio_response(
            self.bot,
            sess,
            user=ctx.author,
            guild=ctx.guild,
            channel=target_ch,
        )
        await ctx.respond(**payload, ephemeral=True)

    @embed.command(
        name="list",
        aliases=["saved"],
        description="List saved embeds and recently sent messages in this server.",
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed_list(self, ctx: bridge.BridgeContext):
        store = get_embed_store(self.bot)
        saved = store.list_saved(ctx.guild.id, limit=20)
        sent = store.list_sent(ctx.guild.id, limit=6)

        if not saved and not sent:
            return await ctx.respond(
                view=ui.notice(
                    f"{emoji.get('embed')} No saved embeds yet — run `/embed create` to build your first panel in under a minute!"
                ),
                ephemeral=True,
            )

        items: list[discord.ui.ViewItem] = [
            discord.ui.TextDisplay(f"### {emoji.get('embed')} Server Embeds"),
        ]

        if saved:
            lines = [f"**Saved Templates ({len(saved)})**"]
            for s in saved[:15]:
                mode_tag = "CV2" if s.draft.render_mode == "cv2" else "Classic"
                fcount = len(s.draft.fields)
                lines.append(
                    f"• **{s.display_name}** — `{mode_tag}` · `{fcount}` field{'s' if fcount != 1 else ''}"
                )
            items.append(discord.ui.TextDisplay("\n".join(lines)))

        if sent:
            items.append(discord.ui.Separator())
            items.append(discord.ui.TextDisplay(f"**Recent Sent Messages ({len(sent)})**"))
            for rec in sent[:5]:
                mode_tag = "CV2" if rec.render_mode == "cv2" else "Classic"
                url = f"https://discord.com/channels/{rec.guild_id}/{rec.channel_id}/{rec.message_id}"
                items.append(
                    discord.ui.Section(
                        discord.ui.TextDisplay(
                            f"**{rec.title}**\n-# <#{rec.channel_id}> · `{mode_tag}` · Updated <t:{rec.updated_at}:R>"
                        ),
                        accessory=discord.ui.Button(label="Jump", style=discord.ButtonStyle.link, url=url),
                    )
                )

        items.append(
            discord.ui.TextDisplay(
                "-# Use `/embed create`, `/embed send <name>`, or `/embed edit`."
            )
        )
        await ctx.respond(
            view=discord.ui.DesignerView(discord.ui.Container(*items, color=ui.ACCENT)),
            ephemeral=True,
        )

    @embed.command(
        name="rename",
        description="Rename a saved embed template.",
    )
    @bridge.bridge_option(
        "name",
        str,
        description="Existing saved embed name",
        required=True,
        autocomplete=_autocomplete_saved,
    )
    @bridge.bridge_option(
        "new_name",
        str,
        description="New name for the saved embed",
        required=True,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed_rename(self, ctx: bridge.BridgeContext, name: str, new_name: str):
        try:
            renamed = get_embed_store(self.bot).rename(
                ctx.guild.id,
                name,
                new_name,
                user_id=ctx.author.id,
            )
        except ValueError as exc:
            return await ctx.respond(view=ui.err(str(exc)), ephemeral=True)
        await ctx.respond(
            view=ui.ok(f"Renamed `{name}` to **{renamed.display_name}**."),
            ephemeral=True,
        )

    @embed.command(
        name="duplicate",
        aliases=["copy", "clone"],
        description="Duplicate a saved embed under a new name.",
    )
    @bridge.bridge_option(
        "name",
        str,
        description="Saved embed to duplicate",
        required=True,
        autocomplete=_autocomplete_saved,
    )
    @bridge.bridge_option(
        "new_name",
        str,
        description="Name for the copy",
        required=True,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed_duplicate(self, ctx: bridge.BridgeContext, name: str, new_name: str):
        try:
            copy_rec = get_embed_store(self.bot).duplicate(
                ctx.guild.id,
                name,
                new_name,
                user_id=ctx.author.id,
            )
        except ValueError as exc:
            return await ctx.respond(view=ui.err(str(exc)), ephemeral=True)
        await ctx.respond(
            view=ui.ok(f"Duplicated `{name}` as **{copy_rec.display_name}**."),
            ephemeral=True,
        )

    @embed.command(
        name="delete",
        aliases=["remove", "rm"],
        description="Delete a saved embed template.",
    )
    @bridge.bridge_option(
        "name",
        str,
        description="Saved embed to delete",
        required=True,
        autocomplete=_autocomplete_saved,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed_delete(self, ctx: bridge.BridgeContext, name: str):
        deleted = get_embed_store(self.bot).delete(ctx.guild.id, name)
        if not deleted:
            return await ctx.respond(
                view=ui.err(f"Saved embed `{name}` not found."),
                ephemeral=True,
            )
        await ctx.respond(view=ui.ok(f"Deleted saved embed `{name}`."), ephemeral=True)

    @embed.command(
        name="export",
        description="Export a saved embed as a Discohook-compatible JSON file.",
    )
    @bridge.bridge_option(
        "name",
        str,
        description="Saved embed to export",
        required=True,
        autocomplete=_autocomplete_saved,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed_export(self, ctx: bridge.BridgeContext, name: str):
        saved = get_embed_store(self.bot).get(ctx.guild.id, name)
        if not saved:
            return await ctx.respond(
                view=ui.err(f"Saved embed `{name}` not found."),
                ephemeral=True,
            )
        view, file = build_export_payload(saved.draft, name=saved.display_name)
        await ctx.respond(view=view, file=file, ephemeral=True)

    @embed.command(
        name="import",
        description="Import an embed from a JSON file or pasted JSON (Aiko or Discohook).",
    )
    @bridge.bridge_option(
        "file",
        discord.Attachment,
        description="JSON file to import (omit on slash to paste or upload in a modal)",
        required=False,
        default=None,
    )
    @bridge.bridge_option(
        "name",
        str,
        description="Optional name to save the imported embed under",
        required=False,
        default=None,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_guild=True)
    async def embed_import(
        self,
        ctx: bridge.BridgeContext,
        file: discord.Attachment | None = None,
        name: str | None = None,
    ):
        att = file
        if att is None and getattr(ctx, "message", None) and ctx.message.attachments:
            att = ctx.message.attachments[0]

        if att is None:
            interaction = getattr(ctx, "interaction", None)
            if interaction is not None:
                return await interaction.response.send_modal(
                    ImportJsonModal(self.bot, channel_id=ctx.channel.id)
                )
            return await ctx.respond(
                view=ui.warn("Attach a `.json` file or run `/embed import` to paste/upload JSON."),
                ephemeral=True,
            )

        if att.size > MAX_IMPORT_BYTES:
            return await ctx.respond(
                view=ui.err(f"Import file too large (max {MAX_IMPORT_BYTES // 1024} KB)."),
                ephemeral=True,
            )

        await ctx.defer(ephemeral=True)
        try:
            raw = await att.read()
            draft, embedded_name = import_embed_json(raw)
        except (ValueError, discord.HTTPException) as exc:
            return await ctx.respond(view=ui.err(f"Import failed: {exc}"), ephemeral=True)

        saved_label = ""
        if name:
            try:
                saved = get_embed_store(self.bot).save(
                    ctx.guild.id,
                    name,
                    draft,
                    user_id=ctx.author.id,
                )
                saved_label = saved.display_name
            except ValueError as exc:
                return await ctx.respond(
                    view=ui.err(f"JSON imported, but saving failed: {exc}"),
                    ephemeral=True,
                )

        note = f"Imported JSON{f' & saved as `{saved_label}`' if saved_label else ''}."
        sess = get_embed_sessions(self.bot).create(
            guild_id=ctx.guild.id,
            owner_id=ctx.author.id,
            channel_id=ctx.channel.id,
            draft=draft,
            active_template_name=saved_label or (embedded_name or ""),
            status_note=note,
        )
        payload = build_studio_response(
            self.bot,
            sess,
            user=ctx.author,
            guild=ctx.guild,
            channel=ctx.channel,
        )
        await ctx.respond(**payload, ephemeral=True)


def setup(bot):
    bot.add_cog(EmbedBuilder(bot))
