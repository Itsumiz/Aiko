import asyncio
import json
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from core.bot import Aiko
from modules.rolemenu._store import (
    EXPORT_SCHEMA_VERSION,
    MAX_TEMP_DURATION_SECONDS,
    RoleEntry,
    RoleMenuStore,
    RolePanel,
    export_panel_config,
    export_panel_json,
    import_panel_config,
    parse_entry_duration,
    parse_schedule_inputs,
    parse_schedule_spec,
    validate_panel_import,
)
from modules.rolemenu._views import (
    RolePanelCooldowns,
    RoleStudioView,
    ScheduleModal,
    StyleRoleModal,
    apply_role_selection,
    build_audit_log_view,
    build_live_panel_view,
    build_panel_export_payload,
    build_panel_stats_view,
    parse_safe_emoji,
    refresh_flipped_scheduled_panels,
    sweep_expired_temp_roles,
)
from modules.rolemenu.rolemenu import RoleStudio


def _count_nodes(nodes: list[dict]) -> int:
    total = 0
    for node in nodes:
        total += 1
        if "components" in node:
            total += _count_nodes(node["components"])
        if "accessory" in node and isinstance(node["accessory"], dict):
            total += 1
    return total


def _walk_components(nodes: list[dict]):
    for node in nodes:
        yield node
        if "components" in node:
            yield from _walk_components(node["components"])
        if "accessory" in node and isinstance(node["accessory"], dict):
            yield node["accessory"]


def _extract_text(view: discord.ui.DesignerView) -> str:
    return "\n".join(
        c.get("content", "")
        for c in _walk_components(view.to_components())
        if isinstance(c.get("content"), str)
    )


class _FakeRole:
    def __init__(self, rid: int, name: str, pos: int = 1, managed: bool = False, default: bool = False):
        self.id = rid
        self.name = name
        self.position = pos
        self.managed = managed
        self._default = default
        self.mention = f"<@&{rid}>"
        self.members: list = []

    def is_default(self) -> bool:
        return self._default

    def __ge__(self, other):
        return self.position >= other.position

    def __lt__(self, other):
        return self.position < other.position


class _FakeMember(discord.Member):
    def __init__(self, held_roles, *, uid: int = 42, name: str = "tester#0001"):
        self._id = uid
        self._name = name
        self._roles_list = list(held_roles)
        self._display_avatar = SimpleNamespace(url="https://example.com/avatar.png")

    @property
    def id(self):
        return self._id

    @property
    def mention(self):
        return f"<@{self._id}>"

    @property
    def display_avatar(self):
        return self._display_avatar

    @property
    def roles(self):
        return self._roles_list

    def __str__(self):
        return self._name

    async def add_roles(self, *rs, reason=None):
        for r in rs:
            if r not in self._roles_list:
                self._roles_list.append(r)

    async def remove_roles(self, *rs, reason=None):
        for r in rs:
            if r in self._roles_list:
                self._roles_list.remove(r)


def _make_fake_inter(member, role_map, *, guild_id: int = 1, channels: dict | None = None):
    r_top = _FakeRole(999, "BotTop", pos=50)
    ch_map = channels or {}
    guild = SimpleNamespace(
        id=guild_id,
        me=SimpleNamespace(top_role=r_top),
        get_role=lambda rid: role_map.get(rid),
        get_channel=lambda cid: ch_map.get(cid),
    )
    resp = SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
    followup = SimpleNamespace(send=AsyncMock())
    return SimpleNamespace(
        guild=guild,
        guild_id=guild_id,
        user=member,
        response=resp,
        followup=followup,
        message=None,
    )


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
        entries = [
            RoleEntry(role_id=100 + i, label=f"Role {i}", description=f"Desc {i}", emoji="🔥", style="primary")
            for i in range(25)
        ]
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
                log_channel_id=888,
                cooldown_seconds=30,
                exclusive_group="palette",
                entries=entries,
            )
        )
        store.bind_message(panel.panel_id, 55, 777)
        loaded = store.get_by_message(777)
        self.assertIsNotNone(loaded)
        self.assertEqual(len(loaded.entries), 25)
        self.assertEqual(loaded.mode, "switch")
        self.assertEqual(loaded.required_role_id, 999)
        self.assertEqual(loaded.log_channel_id, 888)
        self.assertEqual(loaded.cooldown_seconds, 30)
        self.assertEqual(loaded.exclusive_group, "palette")
        self.assertTrue(store.delete(1, panel.panel_id))
        self.assertIsNone(store.get(panel.panel_id))

    def test_store_migration_from_legacy_schema(self):
        # Create the exact pre-Round 3 18-column schema and insert an existing panel
        self.conn.executescript(
            """
            CREATE TABLE rolemenu_panels (
                panel_id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id         INTEGER NOT NULL,
                channel_id       INTEGER,
                message_id       INTEGER,
                title            TEXT NOT NULL DEFAULT 'Pick Your Roles',
                description      TEXT NOT NULL DEFAULT 'Choose roles below to customize your profile.',
                footer           TEXT NOT NULL DEFAULT '',
                color            INTEGER NOT NULL DEFAULT 5793266,
                layout           TEXT NOT NULL DEFAULT 'sections',
                mode             TEXT NOT NULL DEFAULT 'toggle',
                show_counts      INTEGER NOT NULL DEFAULT 0,
                thumbnail_url    TEXT NOT NULL DEFAULT '',
                banner_url       TEXT NOT NULL DEFAULT '',
                required_role_id INTEGER,
                blocked_role_id  INTEGER,
                max_roles        INTEGER NOT NULL DEFAULT 0,
                placeholder      TEXT NOT NULL DEFAULT 'Choose roles...',
                entries          TEXT NOT NULL DEFAULT '[]'
            );
            INSERT INTO rolemenu_panels
                (guild_id, channel_id, message_id, title, layout, mode, entries)
            VALUES
                (7, 88, 99, 'Legacy Colors', 'buttons', 'switch', '[{"role_id": 11, "label": "Red"}]');
            """
        )
        self.conn.commit()

        # Run migration twice to prove idempotency
        store = RoleMenuStore(self.conn)
        store = RoleMenuStore(self.conn)

        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(rolemenu_panels)").fetchall()}
        for expected in ("log_channel_id", "cooldown_seconds", "exclusive_group", "clicks", "grants", "removals", "denied"):
            self.assertIn(expected, cols)

        loaded = store.get_by_message(99)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.title, "Legacy Colors")
        self.assertEqual(loaded.layout, "buttons")
        self.assertEqual(loaded.mode, "switch")
        self.assertEqual(loaded.role_ids, [11])
        self.assertIsNone(loaded.log_channel_id)
        self.assertEqual(loaded.cooldown_seconds, 0)
        self.assertEqual(loaded.exclusive_group, "")
        self.assertEqual((loaded.clicks, loaded.grants, loaded.removals, loaded.denied), (0, 0, 0, 0))

        # Analytics persist and survive config update() without getting overwritten
        store.record_interaction(loaded.panel_id, clicks=4, grants=3, removals=1, denied=1, granted_role_ids=[11, 11, 11])
        loaded.title = "Updated Colors"
        loaded.log_channel_id = 555
        updated = store.update(loaded)
        self.assertIsNotNone(updated)
        self.assertEqual(updated.title, "Updated Colors")
        self.assertEqual(updated.log_channel_id, 555)
        self.assertEqual((updated.clicks, updated.grants, updated.removals, updated.denied), (4, 3, 1, 1))
        stats = store.get_stats(loaded.panel_id)
        self.assertEqual(stats.entry_grants, {11: 3})

    def test_all_3_layouts_and_all_5_studio_tabs_under_40_nodes_with_25_roles(self):
        async def _run():
            bot = Aiko()
            mem_conn = sqlite3.connect(":memory:")
            try:
                bot.loader.load_all()
                store = RoleMenuStore(mem_conn)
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
                            log_channel_id=50,
                            cooldown_seconds=15,
                            exclusive_group="teams",
                            entries=entries,
                        )
                    )
                    store.record_interaction(panel.panel_id, clicks=12, grants=9, removals=2, denied=1, granted_role_ids=[200, 200, 201])
                    panel = store.get(panel.panel_id)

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
                        # Regression (live 400): select defaults must not exceed max_values
                        for node in _walk_components(studio.to_components()):
                            opts = node.get("options") or []
                            defaults = sum(1 for o in opts if o.get("default"))
                            if defaults:
                                self.assertLessEqual(
                                    defaults,
                                    node.get("max_values", 1),
                                    f"Studio tab={tab}: {defaults} defaults > max_values",
                                )
                        # Studio shows panel stats in deck header
                        studio_text = _extract_text(studio)
                        self.assertIn("12", studio_text)
                        self.assertIn("+9", studio_text)

                    # Stats & Export views check
                    stats_view = build_panel_stats_view(bot, panel)
                    self.assertLessEqual(_count_nodes(stats_view.to_components()), discord.ui.DesignerView.MAX_ITEMS)
                    stats_text = _extract_text(stats_view)
                    self.assertIn("Top Roles", stats_text)
                    self.assertIn("**2** grants", stats_text)

                    exp_view, exp_file = build_panel_export_payload(panel)
                    self.assertLessEqual(_count_nodes(exp_view.to_components()), discord.ui.DesignerView.MAX_ITEMS)
                    self.assertTrue(exp_file.filename.endswith(".json"))

                # Verify /roles list renders stats within 40 nodes
                cog = bot.get_cog("RoleStudio")
                responded: list = []

                async def _fake_respond(*, view=None, **kwargs):
                    responded.append(view)

                fake_ctx = SimpleNamespace(
                    guild=SimpleNamespace(id=1),
                    channel=SimpleNamespace(id=10),
                    author=SimpleNamespace(id=1),
                    respond=AsyncMock(side_effect=_fake_respond),
                )
                await cog.list_panels.callback(cog, fake_ctx)
                self.assertEqual(len(responded), 1)
                self.assertLessEqual(_count_nodes(responded[0].to_components()), discord.ui.DesignerView.MAX_ITEMS)
                list_text = _extract_text(responded[0])
                self.assertIn("12", list_text)
                self.assertIn("+9", list_text)
                self.assertIn("-2", list_text)
                self.assertIn("1` denied", list_text)
            finally:
                mem_conn.close()
                for cog in list(bot.cogs.values()):
                    cog.cog_unload()
                bot.db.close()

        asyncio.run(_run())

    def test_role_modes_gates_and_max_limit(self):
        async def _run():
            r1 = _FakeRole(1, "Red", pos=5)
            r2 = _FakeRole(2, "Blue", pos=5)
            r3 = _FakeRole(3, "Green", pos=5)
            r_req = _FakeRole(10, "Verified", pos=5)
            role_map = {r.id: r for r in (r1, r2, r3, r_req)}

            base_entries = [RoleEntry(role_id=1), RoleEntry(role_id=2), RoleEntry(role_id=3)]

            # 1. Switch mode replaces Red with Blue
            m = _FakeMember([r1, r_req])
            p_switch = RolePanel(panel_id=1, guild_id=1, mode="switch", required_role_id=10, entries=base_entries)
            await apply_role_selection(None, _make_fake_inter(m, role_map), p_switch, [2])
            self.assertEqual([r.id for r in m.roles], [10, 2])

            # 2. Required role gate blocks member without Verified
            m_no_req = _FakeMember([])
            await apply_role_selection(None, _make_fake_inter(m_no_req, role_map), p_switch, [1])
            self.assertEqual(m_no_req.roles, [])

            # 3. Add-only adds Red, never removes Red on second click
            m_add = _FakeMember([])
            p_add = RolePanel(panel_id=2, guild_id=1, mode="add_only", entries=base_entries)
            await apply_role_selection(None, _make_fake_inter(m_add, role_map), p_add, [1])
            await apply_role_selection(None, _make_fake_inter(m_add, role_map), p_add, [1])
            self.assertEqual([r.id for r in m_add.roles], [1])

            # 4. Remove-only removes Red, never adds Blue
            p_rem = RolePanel(panel_id=3, guild_id=1, mode="remove_only", entries=base_entries)
            await apply_role_selection(None, _make_fake_inter(m_add, role_map), p_rem, [1, 2])
            self.assertEqual(m_add.roles, [])

            # 5. Toggle with max_roles=2 caps at 2
            m_lim = _FakeMember([])
            p_lim = RolePanel(panel_id=4, guild_id=1, mode="toggle", max_roles=2, entries=base_entries)
            await apply_role_selection(None, _make_fake_inter(m_lim, role_map), p_lim, [1, 2, 3])
            self.assertEqual([r.id for r in m_lim.roles], [1, 2])

        asyncio.run(_run())

    def test_analytics_counting_and_failure_resilience(self):
        async def _run():
            store = RoleMenuStore(self.conn)
            bot = SimpleNamespace(_rolemenu_store=store)

            r1 = _FakeRole(1, "Red", pos=5)
            r2 = _FakeRole(2, "Blue", pos=5)
            r_req = _FakeRole(10, "Verified", pos=5)
            role_map = {r.id: r for r in (r1, r2, r_req)}

            panel = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    title="Colors",
                    mode="toggle",
                    required_role_id=10,
                    entries=[RoleEntry(role_id=1, label="Red"), RoleEntry(role_id=2, label="Blue")],
                )
            )

            # 1. Denied click (missing required role)
            m_unverified = _FakeMember([], uid=101)
            await apply_role_selection(bot, _make_fake_inter(m_unverified, role_map), panel, [1])
            stats = store.get_stats(panel.panel_id)
            self.assertEqual((stats.clicks, stats.grants, stats.removals, stats.denied), (1, 0, 0, 1))
            self.assertEqual(stats.entry_grants, {})

            # 2. Grant Red twice (by two users) and Blue once, then remove Red
            m1 = _FakeMember([r_req], uid=102)
            m2 = _FakeMember([r_req], uid=103)
            await apply_role_selection(bot, _make_fake_inter(m1, role_map), panel, [1])
            await apply_role_selection(bot, _make_fake_inter(m2, role_map), panel, [1, 2])
            await apply_role_selection(bot, _make_fake_inter(m1, role_map), panel, [1])  # removes Red

            stats = store.get_stats(panel.panel_id)
            self.assertEqual(stats.clicks, 4)
            self.assertEqual(stats.grants, 3)
            self.assertEqual(stats.removals, 1)
            self.assertEqual(stats.denied, 1)
            self.assertEqual(stats.top_entries(), [(1, 2), (2, 1)])

            # 3. Stats DB failure must NEVER break the click path!
            def _boom(*args, **kwargs):
                raise sqlite3.OperationalError("database is locked")

            store.record_interaction = _boom  # type: ignore[method-assign]
            m3 = _FakeMember([r_req], uid=104)
            inter = _make_fake_inter(m3, role_map)
            await apply_role_selection(bot, inter, panel, [2])
            self.assertIn(r2, m3.roles)
            inter.followup.send.assert_awaited_once()

        asyncio.run(_run())

    def test_audit_log_build_and_dispatch(self):
        async def _run():
            store = RoleMenuStore(self.conn)
            bot = SimpleNamespace(_rolemenu_store=store)

            r1 = _FakeRole(1, "Gamer", pos=5)
            r_req = _FakeRole(10, "Member", pos=5)
            role_map = {r.id: r for r in (r1, r_req)}

            panel = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    title="Hobbies",
                    mode="toggle",
                    required_role_id=10,
                    log_channel_id=700,
                    entries=[RoleEntry(role_id=1, label="Gamer")],
                )
            )
            member = _FakeMember([r_req], uid=55, name="alice")

            # Direct builder assertions (grant / remove / deny)
            for action, reason in (
                ("grant", ""),
                ("remove", ""),
                ("deny", "Missing required role <@&10>"),
            ):
                view = build_audit_log_view(panel, member, action=action, roles=[r1], reason=reason)
                self.assertLessEqual(_count_nodes(view.to_components()), discord.ui.DesignerView.MAX_ITEMS)
                text = _extract_text(view)
                self.assertIn("<@55>", text)
                self.assertIn("<@&1>", text)
                self.assertIn("Hobbies", text)
                self.assertIn(f"`{action}`", text)
                if reason:
                    self.assertIn(reason, text)

            # End-to-end dispatch to log channel on grant, remove, and deny
            sent_views: list[discord.ui.DesignerView] = []

            async def _capture_send(*, view=None, **kwargs):
                sent_views.append(view)

            log_ch = SimpleNamespace(id=700, send=AsyncMock(side_effect=_capture_send))
            channels = {700: log_ch}

            # Grant
            await apply_role_selection(bot, _make_fake_inter(member, role_map, channels=channels), panel, [1])
            # Remove
            await apply_role_selection(bot, _make_fake_inter(member, role_map, channels=channels), panel, [1])
            # Deny (missing required role)
            denied_member = _FakeMember([], uid=56, name="bob")
            await apply_role_selection(bot, _make_fake_inter(denied_member, role_map, channels=channels), panel, [1])

            self.assertEqual(len(sent_views), 3)
            self.assertIn("`grant`", _extract_text(sent_views[0]))
            self.assertIn("`remove`", _extract_text(sent_views[1]))
            deny_txt = _extract_text(sent_views[2])
            self.assertIn("`deny`", deny_txt)
            self.assertIn("Missing required role", deny_txt)
            self.assertIn("<@56>", deny_txt)

            # Studio log channel set & clear callbacks
            studio = RoleStudioView(
                SimpleNamespace(get_guild=lambda _gid: None, _rolemenu_store=store),
                owner_id=1,
                guild_id=1,
                channel_id=10,
                panel=panel,
                tab="gates",
            )
            fake_inter_set = SimpleNamespace(
                data={"values": ["777"]},
                response=SimpleNamespace(is_done=lambda: False, edit_message=AsyncMock()),
            )
            await studio._on_log_channel(fake_inter_set)
            self.assertEqual(studio.panel.log_channel_id, 777)
            await studio._on_clear_log(fake_inter_set)
            self.assertIsNone(studio.panel.log_channel_id)

        asyncio.run(_run())

    def test_export_import_roundtrip_and_validation_rejects_bad_inputs(self):
        store = RoleMenuStore(self.conn)
        r1 = _FakeRole(101, "Rose", pos=5)
        r2 = _FakeRole(102, "Mint", pos=5)
        r_req = _FakeRole(201, "Verified", pos=5)
        r_blk = _FakeRole(202, "Muted", pos=5)
        r_managed = _FakeRole(301, "BotManaged", pos=5, managed=True)
        r_everyone = _FakeRole(1, "@everyone", pos=0, default=True)
        role_map = {r.id: r for r in (r1, r2, r_req, r_blk, r_managed, r_everyone)}
        guild = SimpleNamespace(id=50, get_role=lambda rid: role_map.get(rid))

        original = store.create(
            RolePanel(
                panel_id=0,
                guild_id=50,
                channel_id=900,
                message_id=901,
                title="Name Colors",
                description="Pick a color below.",
                footer="Server Colors",
                color=0xF47FFF,
                layout="buttons",
                mode="switch",
                show_counts=True,
                thumbnail_url="https://example.com/thumb.png",
                banner_url="https://example.com/banner.png",
                required_role_id=201,
                blocked_role_id=202,
                max_roles=1,
                cooldown_seconds=45,
                exclusive_group="colors",
                placeholder="Pick a color...",
                log_channel_id=902,
                entries=[
                    RoleEntry(role_id=101, label="Rose", description="Soft pink", emoji="🌸", style="danger"),
                    RoleEntry(role_id=102, label="Mint", description="Fresh green", emoji="🌿", style="success"),
                ],
            )
        )

        # Exported dict must have schema_version and must NOT require message/channel/guild IDs
        exported_dict = export_panel_config(original)
        self.assertEqual(exported_dict["schema_version"], EXPORT_SCHEMA_VERSION)
        for forbidden in ("panel_id", "guild_id", "channel_id", "message_id"):
            self.assertNotIn(forbidden, exported_dict)

        exported_json = export_panel_json(original)

        # Round-trip import creates a NEW panel with identical config (except IDs)
        imported = import_panel_config(store, guild, exported_json, channel_id=999)
        self.assertNotEqual(imported.panel_id, original.panel_id)
        self.assertEqual(imported.guild_id, guild.id)
        self.assertEqual(imported.channel_id, 999)
        self.assertIsNone(imported.message_id)
        self.assertEqual(export_panel_config(imported), export_panel_config(original))

        # Invalid JSON / fields rejected
        def _mut(**updates):
            d = dict(exported_dict)
            d.update(updates)
            return d

        with self.assertRaisesRegex(ValueError, "Invalid JSON"):
            validate_panel_import("{not valid json", guild=guild)
        with self.assertRaisesRegex(ValueError, "JSON object"):
            validate_panel_import("[]", guild=guild)
        with self.assertRaisesRegex(ValueError, "schema_version"):
            validate_panel_import(_mut(schema_version=99), guild=guild)
        with self.assertRaisesRegex(ValueError, "mode"):
            validate_panel_import(_mut(mode="magic"), guild=guild)
        with self.assertRaisesRegex(ValueError, "layout"):
            validate_panel_import(_mut(layout="carousel"), guild=guild)
        with self.assertRaisesRegex(ValueError, "thumbnail_url"):
            validate_panel_import(_mut(thumbnail_url="javascript:alert(1)"), guild=guild)
        with self.assertRaisesRegex(ValueError, "banner_url"):
            validate_panel_import(_mut(banner_url="ftp://example.com/banner.png"), guild=guild)
        with self.assertRaisesRegex(ValueError, "title"):
            validate_panel_import(_mut(title="x" * 121), guild=guild)
        with self.assertRaisesRegex(ValueError, "description"):
            validate_panel_import(_mut(description="x" * 1501), guild=guild)
        with self.assertRaisesRegex(ValueError, "entries"):
            validate_panel_import(_mut(entries=[]), guild=guild)
        with self.assertRaisesRegex(ValueError, "entries"):
            validate_panel_import(
                _mut(entries=[{"role_id": 1000 + i} for i in range(26)]),
                guild=guild,
            )
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            validate_panel_import(
                _mut(entries=[{"role_id": 101}, {"role_id": 101}]),
                guild=guild,
            )
        with self.assertRaisesRegex(ValueError, "style"):
            validate_panel_import(
                _mut(entries=[{"role_id": 101, "style": "rainbow"}]),
                guild=guild,
            )
        with self.assertRaisesRegex(ValueError, "emoji"):
            validate_panel_import(
                _mut(entries=[{"role_id": 101, "emoji": "not_emoji"}]),
                guild=guild,
            )
        with self.assertRaisesRegex(ValueError, "cooldown_seconds"):
            validate_panel_import(_mut(cooldown_seconds=-5), guild=guild)
        with self.assertRaisesRegex(ValueError, "exclusive_group"):
            validate_panel_import(_mut(exclusive_group="g" * 41), guild=guild)

        # Missing roles check clearly lists all missing role IDs
        with self.assertRaises(ValueError) as ctx:
            validate_panel_import(
                _mut(
                    required_role_id=7777,
                    entries=[{"role_id": 101}, {"role_id": 8888}, {"role_id": 9999}],
                ),
                guild=guild,
            )
        err_msg = str(ctx.exception)
        self.assertIn("8888", err_msg)
        self.assertIn("9999", err_msg)
        self.assertIn("7777", err_msg)

        # Managed / @everyone roles rejected
        with self.assertRaisesRegex(ValueError, "Unassignable"):
            validate_panel_import(_mut(entries=[{"role_id": 301}]), guild=guild)
        with self.assertRaisesRegex(ValueError, "Unassignable"):
            validate_panel_import(_mut(entries=[{"role_id": 1}]), guild=guild)

    def test_cooldown_deny_and_bounded_tracker(self):
        async def _run():
            store = RoleMenuStore(self.conn)
            bot = SimpleNamespace(_rolemenu_store=store)

            r1 = _FakeRole(1, "Red", pos=5)
            r2 = _FakeRole(2, "Blue", pos=5)
            role_map = {r.id: r for r in (r1, r2)}
            log_views: list = []
            log_ch = SimpleNamespace(id=701, send=AsyncMock(side_effect=lambda *, view=None: log_views.append(view)))

            panel = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    title="Cooldown Panel",
                    mode="toggle",
                    cooldown_seconds=30,
                    log_channel_id=701,
                    entries=[RoleEntry(role_id=1, label="Red"), RoleEntry(role_id=2, label="Blue")],
                )
            )

            member = _FakeMember([], uid=42)

            # First click at t=100 -> succeeds, grants Red, marks cooldown
            inter1 = _make_fake_inter(member, role_map, channels={701: log_ch})
            await apply_role_selection(bot, inter1, panel, [1], now_mono=100.0)
            self.assertEqual([r.id for r in member.roles], [1])
            s1 = store.get_stats(panel.panel_id)
            self.assertEqual((s1.clicks, s1.grants, s1.denied), (1, 1, 0))

            # Second click at t=110 (20s remaining) -> denied with ephemeral wait message, NOT counted as grant
            inter2 = _make_fake_inter(member, role_map, channels={701: log_ch})
            await apply_role_selection(bot, inter2, panel, [2], now_mono=110.0)
            self.assertEqual([r.id for r in member.roles], [1])  # unchanged!
            s2 = store.get_stats(panel.panel_id)
            self.assertEqual((s2.clicks, s2.grants, s2.denied), (2, 1, 1))
            self.assertEqual(s2.entry_grants, {1: 1})  # Blue was NOT granted
            sent_wait_view = inter2.followup.send.call_args.kwargs["view"]
            self.assertIn("20s", _extract_text(sent_wait_view))
            self.assertTrue(inter2.followup.send.call_args.kwargs["ephemeral"])
            # Audit log captured deny with cooldown reason
            self.assertIn("Cooldown", _extract_text(log_views[-1]))

            # Third click at t=131 (after 30s cooldown) -> allowed, grants Blue
            inter3 = _make_fake_inter(member, role_map, channels={701: log_ch})
            await apply_role_selection(bot, inter3, panel, [2], now_mono=131.0)
            self.assertEqual([r.id for r in member.roles], [1, 2])
            s3 = store.get_stats(panel.panel_id)
            self.assertEqual((s3.clicks, s3.grants, s3.denied), (3, 2, 1))

            # Bounded LRU eviction check
            tracker = RolePanelCooldowns(max_entries=2)
            tracker.mark(1, 1, 10, now=1.0)
            tracker.mark(1, 1, 20, now=2.0)
            tracker.mark(1, 1, 30, now=3.0)
            self.assertEqual(tracker.remaining(1, 1, 10, 60, now=4.0), 0.0)  # evicted
            self.assertGreater(tracker.remaining(1, 1, 20, 60, now=4.0), 0.0)
            self.assertGreater(tracker.remaining(1, 1, 30, 60, now=4.0), 0.0)

        asyncio.run(_run())

    def test_exclusive_group_across_panels_with_fakes(self):
        async def _run():
            store = RoleMenuStore(self.conn)
            bot = SimpleNamespace(_rolemenu_store=store)

            r_red = _FakeRole(1, "Team Red", pos=5)
            r_blue = _FakeRole(2, "Team Blue", pos=5)
            r_green = _FakeRole(3, "Team Green", pos=5)
            r_yellow = _FakeRole(4, "Team Yellow", pos=5)
            r_pink = _FakeRole(5, "Color Pink", pos=5)
            r_vip = _FakeRole(6, "VIP", pos=5)
            role_map = {r.id: r for r in (r_red, r_blue, r_green, r_yellow, r_pink, r_vip)}

            panel_a = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    title="Teams North",
                    mode="toggle",
                    exclusive_group="teams",
                    entries=[RoleEntry(role_id=1), RoleEntry(role_id=2)],
                )
            )
            panel_b = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    title="Teams South",
                    mode="toggle",
                    exclusive_group="Teams",  # case-insensitive match!
                    entries=[RoleEntry(role_id=3), RoleEntry(role_id=4)],
                )
            )
            # Different exclusive group — must NOT be touched!
            store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    title="Colors",
                    mode="toggle",
                    exclusive_group="colors",
                    entries=[RoleEntry(role_id=5)],
                )
            )

            # Member currently holds Team Green (Panel B), Color Pink (Colors panel), and VIP (unrelated)
            member = _FakeMember([r_green, r_pink, r_vip], uid=77)
            inter = _make_fake_inter(member, role_map)
            await apply_role_selection(bot, inter, panel_a, [1])

            held_ids = {r.id for r in member.roles}
            self.assertEqual(held_ids, {1, 5, 6})  # Gained Red, removed Green, kept Pink & VIP!

            # Analytics: Panel A recorded 1 grant, Panel B recorded 1 removal
            self.assertEqual(store.get_stats(panel_a.panel_id).grants, 1)
            self.assertEqual(store.get_stats(panel_b.panel_id).removals, 1)

            # Now member gains Team Yellow from Panel B -> removes Team Red from Panel A
            await apply_role_selection(bot, _make_fake_inter(member, role_map), panel_b, [4])
            self.assertEqual({r.id for r in member.roles}, {4, 5, 6})

            # Removing Team Yellow on Panel B (no role gained) must NOT touch any other panel's roles
            member._roles_list.append(r_blue)
            await apply_role_selection(bot, _make_fake_inter(member, role_map), panel_b, [4])
            self.assertEqual({r.id for r in member.roles}, {2, 5, 6})

        asyncio.run(_run())

    def test_duration_and_schedule_parsers_valid_and_invalid(self):
        # Valid temp durations
        self.assertEqual(parse_entry_duration("7d"), 7 * 86400)
        self.assertEqual(parse_entry_duration("12h"), 12 * 3600)
        self.assertEqual(parse_entry_duration("30m"), 30 * 60)
        self.assertEqual(parse_entry_duration("1d 2h 30m"), 86400 + 7200 + 1800)
        self.assertEqual(parse_entry_duration("1w"), 7 * 86400)
        self.assertEqual(parse_entry_duration(""), 0)
        self.assertEqual(parse_entry_duration("0"), 0)
        self.assertEqual(parse_entry_duration("0s"), 0)
        self.assertEqual(parse_entry_duration("permanent"), 0)
        self.assertEqual(parse_entry_duration("none"), 0)
        self.assertEqual(parse_entry_duration("off"), 0)
        self.assertEqual(parse_entry_duration(None), 0)
        self.assertEqual(parse_entry_duration(3600), 3600)

        # Invalid temp durations
        for bad in ("abc", "-5m", "5x", "10", "400d", -1, MAX_TEMP_DURATION_SECONDS + 1, True):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for {bad!r}"):
                parse_entry_duration(bad)

        # Schedule spec & inputs
        base = 1_700_000_000
        self.assertEqual(parse_schedule_spec("in 2h for 3d", now=base), (base + 7200, base + 7200 + 3 * 86400))
        self.assertEqual(parse_schedule_spec("for 12h", now=base), (None, base + 12 * 3600))
        self.assertEqual(parse_schedule_spec("in 30m", now=base), (base + 1800, None))
        self.assertEqual(parse_schedule_spec("clear", now=base), (None, None))
        with self.assertRaises(ValueError):
            parse_schedule_spec("tomorrowish", now=base)

        # Two-field relative schedule inputs
        self.assertEqual(
            parse_schedule_inputs("2h", "3d", now=base),
            (base + 7200, base + 3 * 86400),
        )
        self.assertEqual(
            parse_schedule_inputs("2h", "for 3d", now=base),
            (base + 7200, base + 7200 + 3 * 86400),
        )
        self.assertEqual(
            parse_schedule_inputs("in 2h for 3d", "", now=base),
            (base + 7200, base + 7200 + 3 * 86400),
        )
        self.assertEqual(
            parse_schedule_inputs("clear", "clear", now=base, existing_opens_at=base + 100, existing_closes_at=base + 200),
            (None, None),
        )
        # Close before/equal open rejected
        with self.assertRaisesRegex(ValueError, "Close time must be after open time"):
            parse_schedule_inputs("3d", "2h", now=base)
        with self.assertRaisesRegex(ValueError, "Close time must be after open time"):
            parse_schedule_inputs("2h", "2h", now=base)

    def test_temp_role_expiry_record_extend_and_clear(self):
        async def _run():
            store = RoleMenuStore(self.conn)
            bot = SimpleNamespace(_rolemenu_store=store)

            r_vip = _FakeRole(11, "Temp VIP", pos=5)
            r_perm = _FakeRole(12, "Permanent", pos=5)
            role_map = {r_vip.id: r_vip, r_perm.id: r_perm}

            panel_toggle = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    title="Temp Roles",
                    mode="toggle",
                    entries=[
                        RoleEntry(role_id=11, label="Temp VIP", duration_seconds=3600),
                        RoleEntry(role_id=12, label="Permanent", duration_seconds=0),
                    ],
                )
            )
            panel_add = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    title="Temp Claim",
                    mode="add_only",
                    entries=[RoleEntry(role_id=11, label="Temp VIP", duration_seconds=3600)],
                )
            )

            member = _FakeMember([], uid=501)
            t0 = 1_700_000_000

            # 1. Grant temp role -> records expiry = t0 + 3600
            inter1 = _make_fake_inter(member, role_map)
            await apply_role_selection(bot, inter1, panel_toggle, [11], now_ts=t0)
            self.assertIn(r_vip, member.roles)
            rec = store.get_temp_role(1, 501, 11)
            self.assertIsNotNone(rec)
            self.assertEqual(rec.panel_id, panel_toggle.panel_id)
            self.assertEqual(rec.expires_at, t0 + 3600)
            self.assertIn(f"<t:{t0 + 3600}:R>", _extract_text(inter1.followup.send.call_args.kwargs["view"]))

            # 2. Grant permanent role -> does NOT create expiry row
            await apply_role_selection(bot, _make_fake_inter(member, role_map), panel_toggle, [12], now_ts=t0)
            self.assertIsNone(store.get_temp_role(1, 501, 12))

            # 3. Re-grant in add_only mode at t0 + 1000 -> extends expiry from now
            inter_ext = _make_fake_inter(member, role_map)
            await apply_role_selection(bot, inter_ext, panel_add, [11], now_ts=t0 + 1000)
            rec_ext = store.get_temp_role(1, 501, 11)
            self.assertIsNotNone(rec_ext)
            self.assertEqual(rec_ext.expires_at, t0 + 1000 + 3600)
            self.assertIn("Extended", _extract_text(inter_ext.followup.send.call_args.kwargs["view"]))

            # 4. Direct store re-grant also extends from now
            rec_ext2 = store.record_temp_role(1, 501, 11, panel_toggle.panel_id, 7200, now=t0 + 2000)
            self.assertEqual(rec_ext2.expires_at, t0 + 2000 + 7200)

            # 5. Manual removal via toggle panel clears expiry row
            await apply_role_selection(bot, _make_fake_inter(member, role_map), panel_toggle, [11], now_ts=t0 + 2500)
            self.assertNotIn(r_vip, member.roles)
            self.assertIsNone(store.get_temp_role(1, 501, 11))

            # 6. Manual removal via on_member_update listener also clears expiry row
            store.record_temp_role(1, 501, 11, panel_toggle.panel_id, 3600, now=t0)
            cog = RoleStudio(bot)
            try:
                before = SimpleNamespace(id=501, guild=SimpleNamespace(id=1), roles=[r_vip, r_perm])
                after = SimpleNamespace(id=501, guild=SimpleNamespace(id=1), roles=[r_perm])
                await cog.on_member_update(before, after)
                self.assertIsNone(store.get_temp_role(1, 501, 11))
            finally:
                cog.cog_unload()

        asyncio.run(_run())

    def test_sweeper_removes_expired_logs_audit_and_tolerates_missing_entities(self):
        async def _run():
            store = RoleMenuStore(self.conn)
            t0 = 1_700_000_000

            r_temp = _FakeRole(21, "Event Pass", pos=5)
            r_unexp = _FakeRole(22, "Still Active", pos=5)
            r_high = _FakeRole(23, "Above Bot", pos=99)
            r_top = _FakeRole(999, "BotTop", pos=50)

            member_ok = _FakeMember([r_temp, r_unexp], uid=601, name="alice")
            member_high = _FakeMember([r_high], uid=602, name="bob")
            member_forbid = _FakeMember([r_temp], uid=603, name="charlie")

            async def _forbid_remove(*args, **kwargs):
                raise RuntimeError("Missing Permissions")

            member_forbid.remove_roles = _forbid_remove  # type: ignore[method-assign]

            audit_views: list = []
            log_ch = SimpleNamespace(id=750, send=AsyncMock(side_effect=lambda *, view=None: audit_views.append(view)))

            role_map = {r.id: r for r in (r_temp, r_unexp, r_high)}
            member_map = {601: member_ok, 602: member_high, 603: member_forbid}

            async def _fetch_member(uid):
                return member_map.get(uid)

            guild1 = SimpleNamespace(
                id=1,
                me=SimpleNamespace(top_role=r_top),
                get_role=lambda rid: role_map.get(rid),
                get_member=lambda uid: member_map.get(uid),
                fetch_member=AsyncMock(side_effect=_fetch_member),
                get_channel=lambda cid: log_ch if cid == 750 else None,
            )

            bot = SimpleNamespace(
                _rolemenu_store=store,
                get_guild=lambda gid: guild1 if gid == 1 else None,
            )

            panel = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    title="Event Passes",
                    log_channel_id=750,
                    entries=[RoleEntry(role_id=21, label="Event Pass", duration_seconds=600)],
                )
            )

            # 1. Expired role on present member -> should be removed + audited + row deleted
            store.record_temp_role(1, 601, 21, panel.panel_id, 600, now=t0)
            # 2. Unexpired role -> must stay untouched!
            store.record_temp_role(1, 601, 22, panel.panel_id, 5000, now=t0)
            # 3. Missing member -> row deleted, no crash
            store.record_temp_role(1, 9999, 21, panel.panel_id, 600, now=t0)
            # 4. Missing role -> row deleted, no crash
            store.record_temp_role(1, 601, 8888, panel.panel_id, 600, now=t0)
            # 5. Missing guild -> row deleted, no crash
            store.record_temp_role(777, 601, 21, panel.panel_id, 600, now=t0)
            # 6. Role above bot hierarchy -> skipped safely, row deleted, no crash
            store.record_temp_role(1, 602, 23, panel.panel_id, 600, now=t0)
            # 7. remove_roles raises permission error -> tolerated, row deleted, no crash
            store.record_temp_role(1, 603, 21, panel.panel_id, 600, now=t0)

            removed = await sweep_expired_temp_roles(bot, now=t0 + 600)
            self.assertEqual(removed, 1)

            # Present member lost expired role, kept unexpired role
            self.assertNotIn(r_temp, member_ok.roles)
            self.assertIn(r_unexp, member_ok.roles)

            # All due rows cleaned up, unexpired row preserved
            self.assertIsNone(store.get_temp_role(1, 601, 21))
            self.assertIsNotNone(store.get_temp_role(1, 601, 22))
            self.assertIsNone(store.get_temp_role(1, 9999, 21))
            self.assertIsNone(store.get_temp_role(1, 601, 8888))
            self.assertIsNone(store.get_temp_role(777, 601, 21))
            self.assertIsNone(store.get_temp_role(1, 602, 23))
            self.assertIsNone(store.get_temp_role(1, 603, 21))

            # Audit log written for expired removal
            self.assertEqual(len(audit_views), 1)
            audit_txt = _extract_text(audit_views[0])
            self.assertIn("`remove`", audit_txt)
            self.assertIn("Temporary role expired", audit_txt)
            self.assertIn("<@601>", audit_txt)
            self.assertIn("<@&21>", audit_txt)

            # Cog load starts sweeper loop; cog_unload cancels it
            cog = RoleStudio(bot)
            self.assertTrue(cog._sweep_loop.is_running())
            cog.cog_unload()
            await asyncio.sleep(0)
            self.assertFalse(cog._sweep_loop.is_running())

        asyncio.run(_run())

    def test_schedule_window_boundaries_render_and_sweeper_refresh(self):
        async def _run():
            store = RoleMenuStore(self.conn)
            r1 = _FakeRole(31, "Alpha", pos=5)
            role_map = {31: r1}
            audit_views: list = []
            log_ch = SimpleNamespace(id=760, send=AsyncMock(side_effect=lambda *, view=None: audit_views.append(view)))

            edited_views: list = []
            fake_msg = SimpleNamespace(
                id=8888,
                edit=AsyncMock(side_effect=lambda *, view=None: edited_views.append(view)),
            )
            panel_ch = SimpleNamespace(
                id=761,
                fetch_message=AsyncMock(return_value=fake_msg),
            )
            channels = {760: log_ch, 761: panel_ch}

            guild = SimpleNamespace(
                id=1,
                get_role=lambda rid: role_map.get(rid),
                get_channel=lambda cid: channels.get(cid),
            )
            bot = SimpleNamespace(
                _rolemenu_store=store,
                get_guild=lambda gid: guild if gid == 1 else None,
                get_channel=lambda cid: channels.get(cid),
            )

            opens_at = 1_700_010_000
            closes_at = 1_700_020_000

            panel = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    channel_id=761,
                    message_id=8888,
                    title="Limited Drop",
                    layout="sections",
                    mode="toggle",
                    log_channel_id=760,
                    opens_at=opens_at,
                    closes_at=closes_at,
                    entries=[RoleEntry(role_id=31, label="Alpha", duration_seconds=7 * 86400)],
                )
            )

            # Boundary checks: [opens_at, closes_at)
            self.assertEqual(panel.schedule_state(now=opens_at - 1), "upcoming")
            self.assertFalse(panel.is_open(now=opens_at - 1))
            self.assertEqual(panel.schedule_state(now=opens_at), "open")
            self.assertTrue(panel.is_open(now=opens_at))
            self.assertEqual(panel.schedule_state(now=closes_at - 1), "open")
            self.assertTrue(panel.is_open(now=closes_at - 1))
            self.assertEqual(panel.schedule_state(now=closes_at), "closed")
            self.assertFalse(panel.is_open(now=closes_at))

            # Distinct closed/upcoming rendering across all 3 layouts + duration tag when open
            for layout in ("sections", "buttons", "dropdown"):
                panel.layout = layout
                store.update(panel)
                p = store.get(panel.panel_id)

                v_up = build_live_panel_view(bot, p, now=opens_at - 1)
                self.assertTrue(v_up.is_persistent())
                self.assertLessEqual(_count_nodes(v_up.to_components()), discord.ui.DesignerView.MAX_ITEMS)
                self.assertIn("Opens Soon", _extract_text(v_up))

                v_open = build_live_panel_view(bot, p, now=opens_at)
                self.assertTrue(v_open.is_persistent())
                self.assertLessEqual(_count_nodes(v_open.to_components()), discord.ui.DesignerView.MAX_ITEMS)
                self.assertNotIn("Opens Soon", _extract_text(v_open))
                self.assertNotIn("Role Panel Closed", _extract_text(v_open))
                # Duration tag shown in open UI (TextDisplay for sections, label for buttons/dropdown)
                serialized = json.dumps(v_open.to_components())
                self.assertIn("1w", serialized)

                v_closed = build_live_panel_view(bot, p, now=closes_at)
                self.assertTrue(v_closed.is_persistent())
                self.assertLessEqual(_count_nodes(v_closed.to_components()), discord.ui.DesignerView.MAX_ITEMS)
                self.assertIn("Role Panel Closed", _extract_text(v_closed))

            # Click enforcement at exact boundaries
            member = _FakeMember([], uid=701)

            # 1. opens_at - 1 -> DENIED, analytics denied=1, audit log deny
            inter_before = _make_fake_inter(member, role_map, channels=channels)
            await apply_role_selection(bot, inter_before, panel, [31], now_ts=opens_at - 1)
            self.assertEqual(member.roles, [])
            s1 = store.get_stats(panel.panel_id)
            self.assertEqual((s1.clicks, s1.grants, s1.denied), (1, 0, 1))
            self.assertIn("not open yet", _extract_text(inter_before.followup.send.call_args.kwargs["view"]))
            self.assertIn("`deny`", _extract_text(audit_views[-1]))

            # 2. opens_at -> ALLOWED, role granted
            await apply_role_selection(bot, _make_fake_inter(member, role_map, channels=channels), panel, [31], now_ts=opens_at)
            self.assertEqual([r.id for r in member.roles], [31])
            s2 = store.get_stats(panel.panel_id)
            self.assertEqual((s2.clicks, s2.grants, s2.denied), (2, 1, 1))

            # 3. closes_at - 1 -> ALLOWED (toggle removes role)
            await apply_role_selection(bot, _make_fake_inter(member, role_map, channels=channels), panel, [31], now_ts=closes_at - 1)
            self.assertEqual(member.roles, [])

            # 4. closes_at -> DENIED, analytics denied=2
            inter_after = _make_fake_inter(member, role_map, channels=channels)
            await apply_role_selection(bot, inter_after, panel, [31], now_ts=closes_at)
            self.assertEqual(member.roles, [])
            s4 = store.get_stats(panel.panel_id)
            self.assertEqual(s4.denied, 2)
            self.assertIn("closed", _extract_text(inter_after.followup.send.call_args.kwargs["view"]).lower())

            # Best-effort live message refresh on state flips via sweeper
            state_cache: dict[int, str] = {}
            # First tick seeds state ("upcoming"), no edit yet
            self.assertEqual(await refresh_flipped_scheduled_panels(bot, state_cache, now=opens_at - 10), 0)
            self.assertEqual(state_cache[panel.panel_id], "upcoming")
            # State flips upcoming -> open: refreshes live message!
            self.assertEqual(await refresh_flipped_scheduled_panels(bot, state_cache, now=opens_at), 1)
            self.assertEqual(state_cache[panel.panel_id], "open")
            self.assertNotIn("Opens Soon", _extract_text(edited_views[-1]))
            # Same state on next tick: no redundant edit
            self.assertEqual(await refresh_flipped_scheduled_panels(bot, state_cache, now=opens_at + 60), 0)
            # State flips open -> closed: refreshes live message to closed view!
            self.assertEqual(await refresh_flipped_scheduled_panels(bot, state_cache, now=closes_at), 1)
            self.assertEqual(state_cache[panel.panel_id], "closed")
            self.assertIn("Role Panel Closed", _extract_text(edited_views[-1]))

        asyncio.run(_run())

    def test_studio_entry_duration_and_schedule_modals(self):
        async def _run():
            store = RoleMenuStore(self.conn)
            r1 = _FakeRole(41, "Temp Pass", pos=5)
            guild = SimpleNamespace(id=1, get_role=lambda rid: r1 if rid == 41 else None)
            bot = SimpleNamespace(_rolemenu_store=store, get_guild=lambda gid: guild if gid == 1 else None)

            panel = store.create(
                RolePanel(
                    panel_id=0,
                    guild_id=1,
                    channel_id=10,
                    title="Studio Test",
                    entries=[RoleEntry(role_id=41, label="Temp Pass")],
                )
            )
            studio = RoleStudioView(bot, owner_id=1, guild_id=1, channel_id=10, panel=panel, tab="style")

            # StyleRoleModal stays <= 5 components and validates human durations
            modal = StyleRoleModal(studio, 0, "Temp Pass")
            self.assertLessEqual(len(modal.children), 5)

            inter_edit = SimpleNamespace(
                response=SimpleNamespace(is_done=lambda: False, edit_message=AsyncMock(), send_message=AsyncMock()),
            )
            modal.duration_in.value = "12h"
            await modal.callback(inter_edit)
            self.assertEqual(studio.panel.entries[0].duration_seconds, 12 * 3600)

            # Invalid duration rejected with ephemeral error, existing value preserved
            inter_bad = SimpleNamespace(
                response=SimpleNamespace(is_done=lambda: False, edit_message=AsyncMock(), send_message=AsyncMock()),
            )
            modal.duration_in.value = "notaduration"
            await modal.callback(inter_bad)
            inter_bad.response.send_message.assert_awaited_once()
            self.assertEqual(studio.panel.entries[0].duration_seconds, 12 * 3600)

            # ScheduleModal stays <= 5 components, parses shorthand, and clears
            smodal = ScheduleModal(studio)
            self.assertLessEqual(len(smodal.children), 5)
            smodal.opens_in.value = "in 2h for 3d"
            smodal.closes_in.value = ""
            smodal.clear_chk._value = False
            await smodal.callback(inter_edit)
            self.assertIsNotNone(studio.panel.opens_at)
            self.assertIsNotNone(studio.panel.closes_at)
            self.assertEqual(studio.panel.closes_at - studio.panel.opens_at, 3 * 86400)

            # Studio preview in upcoming/closed state stays <= 40 nodes across all 5 tabs
            for tab in ("build", "style", "gates", "packs", "manage"):
                sv = RoleStudioView(bot, owner_id=1, guild_id=1, channel_id=10, panel=studio.panel, tab=tab)
                self.assertLessEqual(_count_nodes(sv.to_components()), discord.ui.DesignerView.MAX_ITEMS)
                self.assertIn("Opens Soon", _extract_text(sv))

            # Clear via checkbox
            smodal.clear_chk._value = True
            await smodal.callback(inter_edit)
            self.assertIsNone(studio.panel.opens_at)
            self.assertIsNone(studio.panel.closes_at)

        asyncio.run(_run())

    def test_export_import_v1_compat_and_v2_duration_schedule_roundtrip(self):
        store = RoleMenuStore(self.conn)
        r1 = _FakeRole(101, "VIP", pos=5)
        r2 = _FakeRole(102, "Guest", pos=5)
        role_map = {101: r1, 102: r2}
        guild = SimpleNamespace(id=50, get_role=lambda rid: role_map.get(rid))

        # 1. v1 export payload (no duration_seconds, no opens_at/closes_at) imports cleanly with duration=0
        v1_payload = {
            "schema_version": 1,
            "title": "Legacy v1 Panel",
            "description": "Imported from v1",
            "footer": "",
            "color": 0x5865F2,
            "layout": "buttons",
            "mode": "toggle",
            "show_counts": False,
            "thumbnail_url": "",
            "banner_url": "",
            "required_role_id": None,
            "blocked_role_id": None,
            "max_roles": 0,
            "cooldown_seconds": 10,
            "exclusive_group": "",
            "placeholder": "Choose roles...",
            "entries": [
                {"role_id": 101, "label": "VIP", "description": "", "emoji": "", "style": "success"},
                {"role_id": 102, "label": "Guest", "description": "", "emoji": "", "style": "secondary"},
            ],
        }
        v1_imported = import_panel_config(store, guild, json.dumps(v1_payload), channel_id=10)
        self.assertEqual(v1_imported.title, "Legacy v1 Panel")
        self.assertEqual([e.duration_seconds for e in v1_imported.entries], [0, 0])
        self.assertIsNone(v1_imported.opens_at)
        self.assertIsNone(v1_imported.closes_at)

        # 2. v2 export/import round-trips duration_seconds and opens_at/closes_at
        v2_panel = store.create(
            RolePanel(
                panel_id=0,
                guild_id=50,
                title="Timed VIP",
                layout="sections",
                mode="toggle",
                opens_at=1_700_010_000,
                closes_at=1_700_096_400,
                entries=[
                    RoleEntry(role_id=101, label="VIP", duration_seconds=7 * 86400, style="primary"),
                    RoleEntry(role_id=102, label="Guest", duration_seconds=1800, style="secondary"),
                ],
            )
        )
        exported = export_panel_config(v2_panel)
        self.assertEqual(exported["schema_version"], EXPORT_SCHEMA_VERSION)
        self.assertEqual(exported["opens_at"], 1_700_010_000)
        self.assertEqual(exported["closes_at"], 1_700_096_400)
        self.assertEqual(exported["entries"][0]["duration_seconds"], 7 * 86400)
        self.assertEqual(exported["entries"][1]["duration_seconds"], 1800)

        reimported = import_panel_config(store, guild, export_panel_json(v2_panel), channel_id=20)
        self.assertEqual(export_panel_config(reimported), exported)
        self.assertEqual([e.duration_seconds for e in reimported.entries], [7 * 86400, 1800])
        self.assertEqual((reimported.opens_at, reimported.closes_at), (1_700_010_000, 1_700_096_400))

        # 3. Invalid duration_seconds or schedule bounds rejected
        bad_dur = dict(exported)
        bad_dur["entries"] = [{"role_id": 101, "duration_seconds": -10}]
        with self.assertRaisesRegex(ValueError, "duration_seconds"):
            validate_panel_import(bad_dur, guild=guild)

        bad_sched = dict(exported)
        bad_sched["opens_at"] = 1_700_050_000
        bad_sched["closes_at"] = 1_700_010_000
        with self.assertRaisesRegex(ValueError, "closes_at"):
            validate_panel_import(bad_sched, guild=guild)

    def test_store_migration_from_b831827_schema(self):
        # Exact b831827 25-column rolemenu_panels + rolemenu_entry_stats (no opens_at/closes_at/temp_roles)
        self.conn.executescript(
            """
            CREATE TABLE rolemenu_panels (
                panel_id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id         INTEGER NOT NULL,
                channel_id       INTEGER,
                message_id       INTEGER,
                title            TEXT NOT NULL DEFAULT 'Pick Your Roles',
                description      TEXT NOT NULL DEFAULT 'Choose roles below to customize your profile.',
                footer           TEXT NOT NULL DEFAULT '',
                color            INTEGER NOT NULL DEFAULT 5793266,
                layout           TEXT NOT NULL DEFAULT 'sections',
                mode             TEXT NOT NULL DEFAULT 'toggle',
                show_counts      INTEGER NOT NULL DEFAULT 0,
                thumbnail_url    TEXT NOT NULL DEFAULT '',
                banner_url       TEXT NOT NULL DEFAULT '',
                required_role_id INTEGER,
                blocked_role_id  INTEGER,
                max_roles        INTEGER NOT NULL DEFAULT 0,
                placeholder      TEXT NOT NULL DEFAULT 'Choose roles...',
                entries          TEXT NOT NULL DEFAULT '[]',
                log_channel_id   INTEGER,
                cooldown_seconds INTEGER NOT NULL DEFAULT 0,
                exclusive_group  TEXT NOT NULL DEFAULT '',
                clicks           INTEGER NOT NULL DEFAULT 0,
                grants           INTEGER NOT NULL DEFAULT 0,
                removals         INTEGER NOT NULL DEFAULT 0,
                denied           INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE rolemenu_entry_stats (
                panel_id INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                grants   INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (panel_id, role_id)
            );
            INSERT INTO rolemenu_panels
                (guild_id, channel_id, message_id, title, layout, mode, entries,
                 log_channel_id, cooldown_seconds, exclusive_group, clicks, grants, removals, denied)
            VALUES
                (9, 100, 200, 'Round 3 Panel', 'sections', 'toggle',
                 '[{"role_id": 55, "label": "Member", "description": "", "emoji": "", "style": "primary"}]',
                 300, 15, 'teams', 10, 8, 1, 1);
            INSERT INTO rolemenu_entry_stats (panel_id, role_id, grants) VALUES (1, 55, 8);
            """
        )
        self.conn.commit()

        # Migrate twice to verify idempotency
        store = RoleMenuStore(self.conn)
        store = RoleMenuStore(self.conn)

        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(rolemenu_panels)").fetchall()}
        self.assertIn("opens_at", cols)
        self.assertIn("closes_at", cols)

        tables = {
            r[0]
            for r in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        self.assertIn("rolemenu_temp_roles", tables)

        loaded = store.get_by_message(200)
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.title, "Round 3 Panel")
        self.assertEqual(loaded.entries[0].duration_seconds, 0)
        self.assertIsNone(loaded.opens_at)
        self.assertIsNone(loaded.closes_at)
        self.assertEqual((loaded.clicks, loaded.grants, loaded.removals, loaded.denied), (10, 8, 1, 1))
        self.assertEqual(store.get_stats(loaded.panel_id).entry_grants, {55: 8})

        # New Round 4 columns & temp_roles table operate cleanly on migrated DB
        loaded.opens_at = 1_700_000_000
        loaded.closes_at = 1_700_050_000
        loaded.entries[0].duration_seconds = 3600
        updated = store.update(loaded)
        self.assertEqual((updated.opens_at, updated.closes_at), (1_700_000_000, 1_700_050_000))
        self.assertEqual(updated.entries[0].duration_seconds, 3600)
        self.assertEqual((updated.clicks, updated.grants), (10, 8))  # stats untouched

        rec = store.record_temp_role(9, 42, 55, loaded.panel_id, 3600, now=1_700_001_000)
        self.assertIsNotNone(rec)
        self.assertEqual(store.get_temp_role(9, 42, 55).expires_at, 1_700_004_600)


if __name__ == "__main__":
    unittest.main()
