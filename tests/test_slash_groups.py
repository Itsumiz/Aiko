"""Regression tests for bridge-group slash dispatch.

Formerly every group's primary action used ``@bridge.map_to(...)``, which
registers a plain ``SlashCommand`` (not ``BridgeSlashCommand``) and whose
bare-group fallback crashed (ctx passed as ``self``). These tests prove the
explicit-subcommand replacement dispatches for slash, and that a bare group
invocation (no subcommand option) is safe.
"""

import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace

import discord
from discord.ext.bridge import BridgeApplicationContext
from discord.ext.bridge.core import BridgeSlashCommand

from core.bot import Aiko
from modules.tags._store import get_tag_store

GUILD_ID = 987654321

# (cog name, group attribute, expected explicit subcommand)
GROUPS = [
    ("Tags", "tag", "get"),
    ("TempVC", "tempvc", "setup"),
    ("Prefix", "prefix", "list"),
    ("Dev", "module", "list"),
    ("Roles", "role", "info"),
    ("Roles", "selfrole", "setup"),
    ("Moderation", "modlog", "setup"),
    ("Moderation", "case", "view"),
    ("Logs", "logs", "setup"),
    ("Giveaways", "giveaway", "list"),
    ("Sticky", "sticky", "list"),
    ("Starboard", "starboard", "setup"),
    ("Suggestions", "suggestions", "setup"),
    ("Tickets", "ticket", "setup"),
    ("Welcome", "welcome", "setup"),
    ("AutoMod", "automod", "setup"),
    ("RoleStudio", "roles", "studio"),
    ("Verify", "verify", "setup"),
    ("EmbedBuilder", "embed", "create"),
]


def _make_ctx(bot, data):
    perms = SimpleNamespace(
        manage_guild=True,
        manage_channels=True,
        manage_messages=True,
        manage_roles=True,
        moderate_members=True,
        administrator=True,
    )
    guild = SimpleNamespace(id=GUILD_ID, name="TestGuild")
    user = SimpleNamespace(id=999, guild_permissions=perms)
    channel = SimpleNamespace(
        id=222,
        guild=guild,
        type=discord.ChannelType.text,
        permissions_for=lambda _u: perms,
    )
    interaction = SimpleNamespace(
        _state=bot._connection,
        data=data,
        guild=guild,
        user=user,
        channel=channel,
        guild_id=GUILD_ID,
        channel_id=222,
        command=None,
        id=1,
        type=2,
        locale="en-US",
    )
    ctx = BridgeApplicationContext(bot, interaction)
    calls: list = []

    async def fake_respond(*args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(channel=channel)

    ctx.respond = fake_respond
    return ctx, calls


class SlashGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            asyncio.get_event_loop()
        except RuntimeError:
            asyncio.set_event_loop(asyncio.new_event_loop())
        cls.bot = Aiko()
        cls.bot.loader.load_all()
        cls.store = get_tag_store(cls.bot)
        try:
            cls.store.create(GUILD_ID, "testtag", "tag body", 999)
        except ValueError:
            pass

    @classmethod
    def tearDownClass(cls):
        try:
            cls.store.delete(GUILD_ID, "testtag")
        except Exception:
            pass
        cls.bot.db.close()

    def _group(self, cog_name, attr):
        return getattr(self.bot.get_cog(cog_name), attr)

    def test_no_map_to_usage(self):
        root = Path(__file__).resolve().parent.parent / "modules"
        offenders = [
            str(p)
            for p in root.rglob("*.py")
            if "@bridge.map_to(" in p.read_text(encoding="utf-8")
        ]
        self.assertEqual(offenders, [])

    def test_former_mapped_subcommands_are_bridge_commands(self):
        for cog_name, attr, sub_name in GROUPS:
            with self.subTest(group=f"{cog_name}.{attr}"):
                group = self._group(cog_name, attr)
                subs = group.slash_variant.subcommands
                names = [s.name for s in subs]
                self.assertEqual(len(names), len(set(names)), f"duplicate subcommands: {names}")
                match = next((s for s in subs if s.name == sub_name), None)
                self.assertIsNotNone(match, f"{attr} missing /{sub_name}")
                self.assertIsInstance(match, BridgeSlashCommand)
                self.assertIsNone(group.mapped)

    def test_tag_get_slash_dispatch(self):
        async def run():
            ctx, calls = _make_ctx(
                self.bot,
                {"options": [{"name": "get", "type": 1, "options": [{"name": "name", "type": 3, "value": "testtag"}]}]},
            )
            await self._group("Tags", "tag").slash_variant._invoke(ctx)
            return calls

        calls = asyncio.run(run())
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0][0], "tag body")

    def test_tag_bare_group_dispatch(self):
        async def run():
            ctx, calls = _make_ctx(self.bot, {})
            await self._group("Tags", "tag").slash_variant._invoke(ctx)
            return calls

        calls = asyncio.run(run())
        self.assertEqual(len(calls), 1)

    def test_tempvc_setup_slash_dispatch(self):
        async def run():
            ctx, calls = _make_ctx(
                self.bot,
                {"options": [{"name": "setup", "type": 1, "options": []}]},
            )
            await self._group("TempVC", "tempvc").slash_variant._invoke(ctx)
            return calls

        calls = asyncio.run(run())
        self.assertEqual(len(calls), 1)

    def test_roles_studio_slash_dispatch(self):
        async def run():
            ctx, calls = _make_ctx(
                self.bot,
                {"options": [{"name": "studio", "type": 1, "options": []}]},
            )
            await self._group("RoleStudio", "roles").slash_variant._invoke(ctx)
            return calls

        calls = asyncio.run(run())
        self.assertEqual(len(calls), 1)

    def test_roles_bare_group_dispatch(self):
        async def run():
            ctx, calls = _make_ctx(self.bot, {})
            await self._group("RoleStudio", "roles").slash_variant._invoke(ctx)
            return calls

        calls = asyncio.run(run())
        self.assertEqual(len(calls), 1)

    def test_embed_create_slash_dispatch(self):
        async def run():
            ctx, calls = _make_ctx(
                self.bot,
                {"options": [{"name": "create", "type": 1, "options": []}]},
            )
            await self._group("EmbedBuilder", "embed").slash_variant._invoke(ctx)
            return calls

        calls = asyncio.run(run())
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0][1].get("ephemeral"))

    def test_embed_bare_group_dispatch(self):
        async def run():
            ctx, calls = _make_ctx(self.bot, {})
            await self._group("EmbedBuilder", "embed").slash_variant._invoke(ctx)
            return calls

        calls = asyncio.run(run())
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
