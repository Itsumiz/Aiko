import discord
from discord.ext import bridge, commands

from core import ui
from modules.roles._store import get_role_store
from modules.roles._views import SelfRolePanelView, SelfRoleSetupView


def _check_role_hierarchy(ctx: bridge.BridgeContext, role: discord.Role) -> str | None:
    if role.is_default():
        return "You can't assign `@everyone`."
    if role.managed:
        return f"{role.mention} is managed by an integration."
    if role >= ctx.guild.me.top_role:
        return f"{role.mention} is higher than or equal to my top role."
    if ctx.author != ctx.guild.owner and role >= ctx.author.top_role:
        return f"{role.mention} is higher than or equal to your top role."
    return None


class Roles(commands.Cog):
    emoji = "🎭"
    category = "Roles"

    def __init__(self, bot):
        self.bot = bot
        get_role_store(bot)

    # --- Direct role management ---

    async def _role_main(self, ctx: bridge.BridgeContext, role: discord.Role):
        created = discord.utils.format_dt(role.created_at, style="R")
        color = role.color.value if role.color.value else ui.ACCENT
        flags = []
        if role.hoist:
            flags.append("Hoisted")
        if role.mentionable:
            flags.append("Mentionable")
        if role.managed:
            flags.append("Managed")
        flag_str = f"\n**Flags** {', '.join(f'`{f}`' for f in flags)}" if flags else ""

        await ctx.respond(
            view=ui.card(
                f"@{role.name}",
                f"**Color** `{str(role.color)}` · **Members** `{len(role.members)}` · **Position** `{role.position}`\n"
                f"**Created** {created}{flag_str}",
                color=color,
                footer=f"ID {role.id}",
            )
        )

    @bridge.bridge_group(
        name="role",
        aliases=["r"],
        description="Give, remove, toggle, or inspect roles.",
        invoke_without_command=True,
    )
    @bridge.guild_only()
    @bridge.bridge_option("role", discord.Role, description="Role to inspect")
    async def role(self, ctx: bridge.BridgeContext, role: discord.Role):
        await self._role_main(ctx, role)

    @role.command(name="info", description="Show info about a role.")
    @bridge.guild_only()
    @bridge.bridge_option("role", discord.Role, description="Role to inspect")
    async def role_info(self, ctx: bridge.BridgeContext, role: discord.Role):
        await self._role_main(ctx, role)

    @role.command(name="give", aliases=["add", "+"], description="Give a role to a member.")
    @bridge.bridge_option("member", discord.Member, description="Target member")
    @bridge.bridge_option("role", discord.Role, description="Role to give")
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def give_role(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        role: discord.Role,
    ):
        if err := _check_role_hierarchy(ctx, role):
            return await ctx.respond(view=ui.err(err), ephemeral=True)
        if role in member.roles:
            return await ctx.respond(
                view=ui.warn(f"{member.mention} already has {role.mention}."),
                ephemeral=True,
            )
        await member.add_roles(role, reason=f"Given by {ctx.author}")
        await ctx.respond(view=ui.ok(f"Gave {role.mention} to {member.mention}."))

    @role.command(name="remove", aliases=["rm", "-", "take"], description="Remove a role from a member.")
    @bridge.bridge_option("member", discord.Member, description="Target member")
    @bridge.bridge_option("role", discord.Role, description="Role to remove")
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def remove_role(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        role: discord.Role,
    ):
        if err := _check_role_hierarchy(ctx, role):
            return await ctx.respond(view=ui.err(err), ephemeral=True)
        if role not in member.roles:
            return await ctx.respond(
                view=ui.warn(f"{member.mention} doesn't have {role.mention}."),
                ephemeral=True,
            )
        await member.remove_roles(role, reason=f"Removed by {ctx.author}")
        await ctx.respond(view=ui.ok(f"Removed {role.mention} from {member.mention}."))

    @role.command(name="toggle", aliases=["t"], description="Toggle a role on a member.")
    @bridge.bridge_option("member", discord.Member, description="Target member")
    @bridge.bridge_option("role", discord.Role, description="Role to toggle")
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def toggle_role(
        self,
        ctx: bridge.BridgeContext,
        member: discord.Member,
        role: discord.Role,
    ):
        if err := _check_role_hierarchy(ctx, role):
            return await ctx.respond(view=ui.err(err), ephemeral=True)
        if role in member.roles:
            await member.remove_roles(role, reason=f"Toggled off by {ctx.author}")
            return await ctx.respond(view=ui.ok(f"Removed {role.mention} from {member.mention}."))
        await member.add_roles(role, reason=f"Toggled on by {ctx.author}")
        await ctx.respond(view=ui.ok(f"Gave {role.mention} to {member.mention}."))

    # --- Persistent self-role panels ---

    async def _selfrole_main(self, ctx: bridge.BridgeContext):
        await ctx.respond(view=SelfRoleSetupView(self.bot, guild_id=ctx.guild.id), ephemeral=True)

    @bridge.bridge_group(
        name="selfrole",
        aliases=["sr", "rr"],
        description="Build and post persistent self-role panels.",
        invoke_without_command=True,
    )
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def selfrole(self, ctx: bridge.BridgeContext):
        await self._selfrole_main(ctx)

    @selfrole.command(name="setup", description="Interactive self-role panel builder.")
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def selfrole_setup(self, ctx: bridge.BridgeContext):
        await self._selfrole_main(ctx)

    @selfrole.command(name="panel", aliases=["post"], description="Post the current self-role panel here.")
    @bridge.bridge_option("title", str, description="Optional title override", required=False, default=None)
    @bridge.guild_only()
    @bridge.has_permissions(manage_roles=True)
    async def post_panel(self, ctx: bridge.BridgeContext, *, title: str | None = None):
        store = get_role_store(self.bot)
        draft = store.get_draft(ctx.guild.id)
        if not draft.role_ids:
            return await ctx.respond(
                view=ui.warn("Pick roles first with `/selfrole setup`."),
                ephemeral=True,
            )

        panel = store.create_panel(
            ctx.guild.id,
            title.strip() if title else draft.title,
            draft.description,
            draft.role_ids,
        )
        view = SelfRolePanelView(self.bot, guild_id=ctx.guild.id, panel_id=panel.panel_id)
        msg = await ctx.channel.send(view=view)
        store.bind_message(panel.panel_id, msg.id)
        view.track(msg)
        await ctx.respond(view=ui.ok("Self-role panel posted."), ephemeral=True)


def setup(bot):
    bot.add_cog(Roles(bot))
