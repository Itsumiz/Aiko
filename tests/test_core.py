import asyncio
import sqlite3
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import discord
from discord.ext import commands

from core import config, parsers, time as timeutil, ui
from core.bot import Aiko
from modules.roles._store import SelfRoleStore
from modules.tickets._store import TicketStore
from modules.tickets._views import (
    TicketClosedView,
    TicketListView,
    TicketOpenView,
    TicketPanelView,
    TicketSetupView,
)
from modules.utility import _cards


class CoreTests(unittest.TestCase):
    def test_zero_init_py_files(self):
        inits = [
            p
            for p in config.ROOT.rglob("__init__.py")
            if ".venv" not in p.parts and ".local" not in p.parts
        ]
        self.assertEqual(inits, [], f"Found unexpected __init__.py files: {inits}")

    def test_duration_parser(self):
        self.assertEqual(int(timeutil.parse_duration("10d20m4s").total_seconds()), 10 * 86400 + 20 * 60 + 4)
        self.assertEqual(int(timeutil.parse_duration("1w 2h 30mins").total_seconds()), 7 * 86400 + 2 * 3600 + 1800)
        self.assertEqual(timeutil.format_duration(90061), "1d 1h 1m 1s")
        with self.assertRaises(ValueError):
            timeutil.parse_duration("not-a-duration")

    def test_smart_match_and_ambiguity(self):
        items = [
            SimpleNamespace(name="mod-log"),
            SimpleNamespace(name="general"),
            SimpleNamespace(name="test-one"),
            SimpleNamespace(name="test-two"),
        ]
        matched = parsers.smart_match("modlog", items, keys=lambda x: [x.name], display=lambda x: x.name, kind="channel")
        self.assertEqual(matched.name, "mod-log")

        fuzzy = parsers.smart_match("genral", items, keys=lambda x: [x.name], display=lambda x: x.name, kind="channel")
        self.assertEqual(fuzzy.name, "general")

        with self.assertRaises(commands.BadArgument):
            parsers.smart_match("test", items, keys=lambda x: [x.name], display=lambda x: x.name, kind="channel")

    def test_smart_user_never_leaks_cross_guild(self):
        other_user = SimpleNamespace(id=999, name="alex", display_name="Alex", global_name="Alex")
        ctx = SimpleNamespace(
            guild=SimpleNamespace(members=[], get_member=lambda uid: None),
            bot=SimpleNamespace(users=[other_user], get_user=lambda uid: None),
        )
        with self.assertRaises(commands.UserNotFound):
            asyncio.run(parsers.SmartUser().convert(ctx, "alex"))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_selfrole_panel_message_binding_and_migration(self):
        # Simulate legacy table without message_id
        self.conn.execute(
            "CREATE TABLE selfrole_panels ("
            "panel_id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, "
            "title TEXT NOT NULL, description TEXT NOT NULL, role_ids TEXT NOT NULL)"
        )
        self.conn.commit()

        store = SelfRoleStore(self.conn)
        panel = store.create_panel(1, "Roles", "Pick", [10, 20])
        store.bind_message(panel.panel_id, 555)
        found = store.get_panel_by_message(555)
        self.assertIsNotNone(found)
        self.assertEqual(found.role_ids, [10, 20])

    def test_ticket_store_migration_and_advanced_features(self):
        # Simulate legacy schema before upgrade
        self.conn.executescript(
            """
            CREATE TABLE ticket_config (
                guild_id INTEGER PRIMARY KEY,
                category_id INTEGER, staff_role_id INTEGER, log_channel_id INTEGER,
                counter INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE tickets (
                channel_id INTEGER PRIMARY KEY, guild_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL, number INTEGER NOT NULL,
                reason TEXT NOT NULL DEFAULT '', claimed_by INTEGER,
                closed_by INTEGER, status TEXT NOT NULL DEFAULT 'open'
            );
            INSERT INTO ticket_config (guild_id, counter) VALUES (42, 3);
            """
        )
        self.conn.commit()

        store = TicketStore(self.conn)
        cfg = store.get_config(42)
        self.assertEqual(cfg.counter, 3)
        self.assertEqual(cfg.max_open, 1)
        self.assertTrue(cfg.dm_transcript)

        store.update_config(42, max_open=3, dm_transcript=False, welcome_msg="Hi {user}")
        cfg2 = store.get_config(42)
        self.assertEqual(cfg2.max_open, 3)
        self.assertFalse(cfg2.dm_transcript)
        self.assertEqual(cfg2.welcome_msg, "Hi {user}")

        # Custom topics
        self.assertFalse(store.has_custom_topics(42))
        store.upsert_topic(42, "Billing", "Payment help", staff_role_id=777)
        self.assertTrue(store.has_custom_topics(42))
        self.assertEqual(store.get_topic(42, "billing").staff_role_id, 777)

        # Tickets, priority, close reason, stats
        num = store.next_number(42)
        self.assertEqual(num, 4)
        rec = store.create_ticket(
            channel_id=1001, guild_id=42, owner_id=10, number=num, reason="Help", topic="Billing"
        )
        self.assertEqual(rec.priority, "normal")
        rec = store.set_priority(1001, "urgent")
        self.assertEqual(rec.priority, "urgent")
        store.set_claimed(1001, 88)
        rec = store.set_status(1001, "closed", closed_by=88, close_reason="Fixed")
        self.assertEqual(rec.close_reason, "Fixed")
        self.assertIsNotNone(rec.closed_at)

        stats = store.get_stats(42)
        self.assertEqual(stats.total, 4)
        self.assertEqual(stats.closed_count, 1)
        self.assertEqual(stats.top_staff, [(88, 1)])

        # Blacklist
        store.add_blacklist(42, 55, reason="spam", added_by=88)
        self.assertEqual(store.get_blacklist_entry(42, 55).reason, "spam")
        self.assertTrue(store.remove_blacklist(42, 55))
        self.assertIsNone(store.get_blacklist_entry(42, 55))


class UtilityAndBotTests(unittest.TestCase):
    def test_utility_parsers(self):
        self.assertEqual(_cards.parse_timestamp_input("2026-12-31 23:59"), 1798761540)
        self.assertGreater(_cards.parse_timestamp_input("in 2h30m"), _cards.parse_timestamp_input("now"))
        self.assertEqual(_cards.parse_snowflake("<@1456581374944219161>"), 1456581374944219161)
        self.assertEqual(_cards.parse_color("#5865F2"), 0x5865F2)
        self.assertEqual(_cards.parse_color("rgb(88, 101, 242)"), 0x5865F2)

    def test_all_modules_load_and_views_serialize(self):
        async def _run():
            bot = Aiko()
            bot.debug_guilds = [123456789]
            try:
                loaded, failed = bot.loader.load_all()
                self.assertEqual(failed, 0)
                self.assertGreaterEqual(loaded, 11)

                user_install_count = 0
                for cmd in bot.pending_application_commands:
                    payload = cmd.to_dict()
                    if payload.get("integration_types") and 1 in payload["integration_types"]:
                        self.assertIsNone(cmd.guild_ids)
                        user_install_count += 1
                self.assertGreaterEqual(user_install_count, 18)

                def _count_nodes(nodes: list[dict]) -> int:
                    total = 0
                    for node in nodes:
                        total += 1
                        if "components" in node:
                            total += _count_nodes(node["components"])
                        if "accessory" in node and isinstance(node["accessory"], dict):
                            total += 1
                    return total

                self.assertEqual(len(ui._REGISTRY), 15)
                for cls in ui._REGISTRY.values():
                    v = cls(bot)
                    self.assertTrue(v.is_persistent(), f"{cls.__name__} must be persistent")
                    payload = v.to_components()
                    self.assertTrue(payload)
                    self.assertLessEqual(
                        _count_nodes(payload),
                        discord.ui.DesignerView.MAX_ITEMS,
                        f"{cls.__name__} exceeded 40 CV2 components",
                    )
            finally:
                bot.db.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
