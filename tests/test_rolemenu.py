import asyncio
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from core.bot import Aiko
from modules.rolemenu._store import RoleEntry, RoleMenuStore, RolePanel
from modules.rolemenu._views import (
    RoleStudioView,
    apply_role_selection,
    build_live_panel_view,
    parse_safe_emoji,
)


def _count_nodes(nodes: list[dict]) -> int:
    total = 0
    for node in nodes:
        total += 1
        if "components" in node:
            total += _count_nodes(node["components"])
        if "accessory" in node and isinstance(node["accessory"], dict):
            total += 1
    return total


class _FakeRole:
    def __init__(self, rid: int, name: str, pos: int = 1, managed: bool = False):
        self.id = rid
        self.name = name
        self.position = pos
        self.managed = managed
        self.mention = f"<@&{rid}>"
        self.members: list = []

    def is_default(self) -> bool:
        return False

    def __ge__(self, other):
        return self.position >= other.position

    def __lt__(self, other):
        return self.position < other.position


class RoleMenuTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_emoji_validator(self):
        self.assertEqual(parse_safe_emoji("🔥"), "🔥")
        self.assertIsInstance(parse_safe_emoji("<:star:123456789012345678>"), discord.PartialEmoji)
        self.assertIsNone(parse_safe_emoji("not_an_emoji"))
        self.assertIsNone(parse_safe_emoji("✦"))
        self.assertIsNone(parse_safe_emoji(""))

    def test_store_crud_and_25_entries(self):
        store = RoleMenuStore(self.conn)
        entries = [RoleEntry(role_id=100 + i, label=f"Role {i}", description=f"Desc {i}", emoji="🔥", style="primary") for i in range(25)]
        panel = store.create(
            RolePanel(
                panel_id=0,
                guild_id=1,
                title="Colors",
                description="Pick one",
                layout="buttons",
                mode="switch",
                show_counts=True,
                required_role_id=999,
                max_roles=3,
                entries=entries,
            )
        )
        store.bind_message(panel.panel_id, 55, 777)
        loaded = store.get_by_message(777)
        self.assertIsNotNone(loaded)
        self.assertEqual(len(loaded.entries), 25)
        self.assertEqual(loaded.mode, "switch")
        self.assertEqual(loaded.required_role_id, 999)
        self.assertTrue(store.delete(1, panel.panel_id))
        self.assertIsNone(store.get(panel.panel_id))

    def test_all_3_layouts_and_all_5_studio_tabs_under_40_nodes_with_25_roles(self):
        async def _run():
            bot = Aiko()
            try:
                bot.loader.load_all()
                store = RoleMenuStore(bot.db.conn)
                bot._rolemenu_store = store
                entries = [
                    RoleEntry(role_id=200 + i, label=f"Role {i}", description="Cool role", emoji="🔥", style="success")
                    for i in range(25)
                ]

                for layout in ("sections", "buttons", "dropdown"):
                    panel = store.create(
                        RolePanel(
                            panel_id=0,
                            guild_id=1,
                            channel_id=10,
                            message_id=900 + len(layout),
                            title=f"Panel {layout}",
                            description="Choose wisely",
                            footer="Footer note",
                            layout=layout,
                            mode="switch",
                            show_counts=True,
                            thumbnail_url="https://example.com/thumb.png",
                            banner_url="https://example.com/banner.png",
                            entries=entries,
                        )
                    )
                    # Live persistent view check
                    live = build_live_panel_view(bot, panel)
                    self.assertTrue(live.is_persistent(), f"{layout} must be persistent")
                    live_nodes = _count_nodes(live.to_components())
                    self.assertLessEqual(live_nodes, discord.ui.DesignerView.MAX_ITEMS, f"{layout} live exceeded 40 ({live_nodes})")

                    # All 5 Studio tabs check
                    for tab in ("build", "style", "gates", "packs", "manage"):
                        studio = RoleStudioView(bot, owner_id=1, guild_id=1, channel_id=10, panel=panel, tab=tab)
                        studio_nodes = _count_nodes(studio.to_components())
                        self.assertLessEqual(
                            studio_nodes,
                            discord.ui.DesignerView.MAX_ITEMS,
                            f"Studio layout={layout} tab={tab} exceeded 40 ({studio_nodes})",
                        )
            finally:
                for cog in list(bot.cogs.values()):
                    cog.cog_unload()
                bot.db.close()

        asyncio.run(_run())

    def test_role_modes_gates_and_max_limit(self):
        async def _run():
            r_top = _FakeRole(999, "BotTop", pos=50)
            r1 = _FakeRole(1, "Red", pos=5)
            r2 = _FakeRole(2, "Blue", pos=5)
            r3 = _FakeRole(3, "Green", pos=5)
            r_req = _FakeRole(10, "Verified", pos=5)
            role_map = {r.id: r for r in (r1, r2, r3, r_req)}

            class _FakeMember(discord.Member):
                def __init__(self, held_roles):
                    self._id = 42
                    self._roles_list = list(held_roles)

                @property
                def id(self):
                    return self._id

                @property
                def roles(self):
                    return self._roles_list

                async def add_roles(self, *rs, reason=None):
                    for r in rs:
                        if r not in self._roles_list:
                            self._roles_list.append(r)

                async def remove_roles(self, *rs, reason=None):
                    for r in rs:
                        if r in self._roles_list:
                            self._roles_list.remove(r)

            def make_member(held_roles):
                return _FakeMember(held_roles)

            def make_inter(member):
                guild = SimpleNamespace(
                    id=1,
                    me=SimpleNamespace(top_role=r_top),
                    get_role=lambda rid: role_map.get(rid),
                )
                resp = SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock())
                followup = SimpleNamespace(send=AsyncMock())
                return SimpleNamespace(guild=guild, user=member, response=resp, followup=followup, message=None)

            base_entries = [RoleEntry(role_id=1), RoleEntry(role_id=2), RoleEntry(role_id=3)]

            # 1. Switch mode replaces Red with Blue
            m = make_member([r1, r_req])
            p_switch = RolePanel(panel_id=1, guild_id=1, mode="switch", required_role_id=10, entries=base_entries)
            await apply_role_selection(None, make_inter(m), p_switch, [2])
            self.assertEqual([r.id for r in m.roles], [10, 2])

            # 2. Required role gate blocks member without Verified
            m_no_req = make_member([])
            await apply_role_selection(None, make_inter(m_no_req), p_switch, [1])
            self.assertEqual(m_no_req.roles, [])

            # 3. Add-only adds Red, never removes Red on second click
            m_add = make_member([])
            p_add = RolePanel(panel_id=2, guild_id=1, mode="add_only", entries=base_entries)
            await apply_role_selection(None, make_inter(m_add), p_add, [1])
            await apply_role_selection(None, make_inter(m_add), p_add, [1])
            self.assertEqual([r.id for r in m_add.roles], [1])

            # 4. Remove-only removes Red, never adds Blue
            p_rem = RolePanel(panel_id=3, guild_id=1, mode="remove_only", entries=base_entries)
            await apply_role_selection(None, make_inter(m_add), p_rem, [1, 2])
            self.assertEqual(m_add.roles, [])

            # 5. Toggle with max_roles=2 caps at 2
            m_lim = make_member([])
            p_lim = RolePanel(panel_id=4, guild_id=1, mode="toggle", max_roles=2, entries=base_entries)
            await apply_role_selection(None, make_inter(m_lim), p_lim, [1, 2, 3])
            self.assertEqual([r.id for r in m_lim.roles], [1, 2])

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
