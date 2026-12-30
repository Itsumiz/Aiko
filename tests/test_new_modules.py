import asyncio
import sqlite3
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import discord

from core import ui
from core.bot import Aiko
from modules.afk._store import AfkStore
from modules.announce._store import AnnounceStore, CardDraft
from modules.announce._views import AnnounceStudioView, build_card_container, build_card_containers
from modules.applications._store import ApplicationStore
from modules.applications._views import AppStudioView, _clean_answer_lines, _clean_question
from modules.audit._store import AuditStore
from modules.boosts._store import BoostStore
from modules.events._store import EventStore
from modules.modplus._store import ModPlusStore
from modules.raffles._store import RaffleStore
from modules.raffles._views import evaluate_member
from modules.schedules._store import ScheduleStore
from modules.servercfg._store import ServerCfgStore
from modules.shield._store import ShieldStore
from modules.shield.shield import _match_word
from modules.todo._store import TodoStore
from modules.verify._store import VerifyStore


class NewModuleStoreTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_events_capacity_and_waitlist_promotion(self):
        s = EventStore(self.conn)
        ev = s.create(
            message_id=100,
            guild_id=1,
            channel_id=10,
            host_id=5,
            title="Movie Night",
            description="Popcorn!",
            location="#stage",
            starts_at=int(datetime.now(UTC).timestamp()) + 3600,
            capacity=1,
        )
        self.assertEqual(ev.capacity, 1)
        self.assertEqual(s.set_rsvp(100, 11, "going"), ("going", None))
        self.assertEqual(s.set_rsvp(100, 12, "going"), ("waitlist", None))
        # User 11 toggles off -> user 12 promoted from waitlist
        self.assertEqual(s.set_rsvp(100, 11, "going"), ("removed", 12))
        rec = s.get(100)
        self.assertEqual(rec.rsvps["going"], [12])
        self.assertEqual(rec.rsvps["waitlist"], [])

    def test_afk_store(self):
        s = AfkStore(self.conn)
        s.set_afk(1, 50, "Grabbing coffee", prev_nick="Kaity")
        self.assertIsNotNone(s.get_afk(1, 50))
        s.record_ping(1, 50, 99, 200, 300, "hey are you there?")
        rec, pings = s.clear_afk(1, 50)
        self.assertEqual(rec.prev_nick, "Kaity")
        self.assertEqual(len(pings), 1)
        self.assertIsNone(s.get_afk(1, 50))

    def test_applications_store(self):
        s = ApplicationStore(self.conn)
        form = s.upsert_form(1, "Moderator", "Keep chat friendly", ["Why mod?", "Timezone?"])
        s.update_form_targets(form.form_id, review_channel_id=500, accept_role_id=600)
        sub = s.create_submission(guild_id=1, form=form, user_id=77, answers=[("Why mod?", "I love helping")])
        s.bind_submission_message(sub.sub_id, 500, 9000)
        self.assertEqual(s.get_submission_by_message(9000).sub_id, sub.sub_id)
        decided = s.decide_submission(sub.sub_id, "accepted", 88, "Welcome aboard!")
        self.assertEqual(decided.status, "accepted")

    def test_announce_templates_and_container(self):
        s = AnnounceStore(self.conn)
        draft = CardDraft(title="Rules", body="Be kind", footer="Staff", color=0x57F287, links=[("Docs", "https://example.com")])
        name = s.save_template(1, "Rules", draft)
        loaded = s.load_template(1, name)
        self.assertEqual(loaded.title, "Rules")
        self.assertEqual(loaded.links, [("Docs", "https://example.com")])
        c = build_card_container(loaded)
        self.assertIsInstance(c, discord.ui.Container)

    def test_verify_boosts_schedules_stores(self):
        v = VerifyStore(self.conn)
        v.update(1, verified_role_id=10, mode="rules")
        self.assertEqual(v.record_verified(1, 55), 1)
        self.assertEqual(v.get(1).verified_count, 1)

        b = BoostStore(self.conn)
        b.update_config(1, channel_id=20, allow_custom_roles=True)
        b.set_booster_role(1, 55, 777)
        self.assertEqual(b.clear_booster_role(1, 55), 777)

        sc = ScheduleStore(self.conn)
        rec = sc.create(
            guild_id=1,
            channel_id=30,
            author_id=5,
            title="Daily Check-In",
            content="Good morning!",
            color=ui.ACCENT,
            interval_sec=86400,
            next_run=10,
        )
        self.assertEqual(len(sc.get_due()), 1)
        sc.mark_ran(rec)
        updated = sc.get(rec.sched_id)
        self.assertEqual(updated.runs, 1)
        self.assertGreater(updated.next_run, int(datetime.now(UTC).timestamp()))

    def test_raffles_eligibility_and_weights(self):
        r = RaffleStore(self.conn)
        rec = r.create(
            message_id=400,
            guild_id=1,
            channel_id=10,
            host_id=5,
            prize="Nitro",
            winner_count=1,
            ends_at=1,
            required_role_id=100,
            min_account_days=14,
            bonus_role_id=200,
            bonus_multiplier=3,
            booster_multiplier=2,
        )
        now = datetime.now(UTC)
        good = SimpleNamespace(
            roles=[SimpleNamespace(id=100), SimpleNamespace(id=200)],
            created_at=now - timedelta(days=60),
            joined_at=now - timedelta(days=30),
            premium_since=now - timedelta(days=10),
        )
        ok, fails, weight, bonuses = evaluate_member(good, rec)
        self.assertTrue(ok)
        self.assertEqual(fails, [])
        self.assertEqual(weight, 4)  # 3x bonus role + 1 extra for booster
        self.assertEqual(len(bonuses), 2)

        r.toggle_entry(400, 11, weight)
        finished, winners = r.finish(400)
        self.assertTrue(finished.ended)
        self.assertEqual(winners, [11])

    def test_modplus_shield_audit_todo_servercfg(self):
        mp = ModPlusStore(self.conn)
        mp.set_tempban(1, 50, 9, "Spam", 1)
        self.assertEqual(len(mp.get_due_tempbans()), 1)
        note = mp.add_note(1, 50, 9, "Watch closely")
        self.assertEqual(len(mp.list_notes(1, 50)), 1)
        self.assertTrue(mp.delete_note(1, note.note_id))

        sh = ShieldStore(self.conn)
        sh.update(1, blocked_words=["badword", "free*nitro"], dup_spam=True, min_account_days=7)
        self.assertEqual(_match_word("get free super nitro now", sh.get(1).blocked_words), "free*nitro")
        sh.save_lockdown_snapshot(1, [(100, None, 0), (101, 1, 5)])
        self.assertTrue(sh.is_locked_down(1))
        sh.clear_lockdown_snapshot(1)
        self.assertFalse(sh.is_locked_down(1))

        au = AuditStore(self.conn)
        au.record_join(1, 50, 9, "abc123")
        self.assertEqual(au.top_inviters(1), [(9, 1)])

        td = TodoStore(self.conn)
        item = td.add(50, "Ship Aiko", priority="high", pinned=True)
        td.toggle_done(50, item.todo_id)
        self.assertEqual(td.clear_done(50), 1)

        cfg = ServerCfgStore(self.conn)
        self.assertTrue(cfg.toggle_cog(1, "Afk"))
        self.assertTrue(cfg.is_disabled(1, "Afk"))
        self.assertFalse(cfg.is_disabled(1, "ServerCfg"))  # Protected
        backup = cfg.export_guild_backup(1)
        self.assertIn("shield_config", backup["tables"])
        tbls, rows = cfg.restore_guild_backup(2, backup)
        self.assertGreaterEqual(tbls, 2)
        self.assertGreaterEqual(rows, 2)
        self.assertTrue(cfg.is_disabled(2, "Afk"))

        # Privacy export & erase
        td.add(77, "My secret task")
        exp = cfg.export_user_data(77)
        self.assertIn("user_todos", exp["records"])
        erased = cfg.erase_user_data(77, ["personal"])
        self.assertGreaterEqual(erased, 1)

    def test_applications_markdown_sanitization_and_studio(self):
        # Special characters & accidental markdown/newlines must never break review layout
        q = _clean_question("1. **Why** do you\nwant *access*?")
        self.assertNotIn("\n", q)
        self.assertNotIn("**", q)
        self.assertFalse(q.startswith("1."))

        ans = _clean_answer_lines("จ-พฤ 16.00-20.00\n\n# heading *bold* :)\n> quote")
        self.assertEqual(len(ans.splitlines()), 3)
        self.assertNotIn("\n\n", ans)
        self.assertIn(r"\*bold\*", ans)

        async def _run():
            bot = Aiko()
            try:
                bot.loader.load_all()
                store = ApplicationStore(bot.db.conn)
                bot._app_store = store
                f = store.upsert_form(1, "Beta Tester", "Test early builds", ["Why?", "Hours?"])
                store.update_panel_config(1, panel_channel_id=100, panel_message_id=200)
                store.update_form_targets(f.form_id, review_channel_id=300, accept_role_id=400, ping_role_id=500)
                for tab in ("forms", "routing", "panel"):
                    view = AppStudioView(bot, owner_id=1, guild_id=1, channel_id=100, active_form_id=f.form_id, tab=tab)
                    self.assertTrue(view.to_components())
            finally:
                for cog in list(bot.cogs.values()):
                    cog.cog_unload()
                bot.db.close()

        asyncio.run(_run())

    def test_announce_studio_view_serializes_within_cv2_limit(self):
        async def _run():
            bot = Aiko()
            try:
                bot.loader.load_all()
                view = AnnounceStudioView(bot, owner_id=1, guild_id=1, target_channel_id=1)
                payload = view.to_components()
                self.assertEqual(len(payload), 3)  # 2 clean-dark preview containers + 1 control deck
                self.assertEqual(len(build_card_containers(CardDraft())), 2)
            finally:
                for cog in list(bot.cogs.values()):
                    cog.cog_unload()
                bot.db.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
