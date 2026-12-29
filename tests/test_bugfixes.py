import asyncio
import sqlite3
import unittest
from types import SimpleNamespace
from unittest import mock

import discord

from modules.automod import automod as automod_module
from modules.automod.automod import AutoMod
from modules.automod._store import AutoModConfig
from modules.dev import ModulesView
from modules.giveaways._store import get_giveaway_store
from modules.giveaways.giveaways import Giveaways
from modules.mod._store import get_mod_store
from modules.reminders.reminders import Reminders
from modules.reminders._store import get_reminder_store
from modules.tickets._store import TicketStore
from modules.tickets._views import TicketPanelView
from modules.utility.utility import Utility
from core import ui


class _DummyHTTPException(discord.HTTPException):
    def __init__(self):
        pass


class _AsyncRecorder:
    def __init__(self, *, error: Exception | None = None, result=None):
        self.calls = []
        self.error = error
        self.result = result

    async def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.error is not None:
            raise self.error
        return self.result


class _ActionCtx:
    def __init__(self, *, is_app: bool):
        self.is_app = is_app
        self.author = SimpleNamespace(id=1)
        self.guild = None
        self.message = None
        self.responses = []

    async def respond(self, *args, **kwargs):
        self.responses.append((args, kwargs))
        return SimpleNamespace()


def _has_label(node, label: str) -> bool:
    if isinstance(node, dict):
        return node.get("label") == label or any(
            _has_label(value, label) for value in node.values()
        )
    if isinstance(node, list):
        return any(_has_label(item, label) for item in node)
    return False


class BugfixTests(unittest.TestCase):
    def test_automod_warn_creates_case_and_logs(self):
        conn = sqlite3.connect(":memory:")
        bot = SimpleNamespace(
            db=SimpleNamespace(conn=conn),
            user=SimpleNamespace(id=42),
        )
        cog = AutoMod(bot)

        class FakeMember:
            id = 7

        member = FakeMember()
        deleted = []
        logged = []

        async def delete():
            deleted.append(True)

        async def dispatch_case_log(b, guild, case):
            logged.append((b, guild, case))

        guild = SimpleNamespace(id=10, owner_id=1, me=None)
        message = SimpleNamespace(
            delete=delete,
            guild=guild,
            author=member,
            channel=SimpleNamespace(id=99),
        )
        cfg = AutoModConfig(guild_id=10, action="warn")

        async def run():
            with mock.patch.object(automod_module.discord, "Member", FakeMember), mock.patch.object(
                automod_module, "dispatch_case_log", dispatch_case_log
            ):
                await cog._enforce(cfg, message, "Spam flood")

        asyncio.run(run())
        self.assertEqual(deleted, [True])
        self.assertEqual(len(logged), 1)
        case = logged[0][2]
        self.assertEqual(case.action, "warn")
        self.assertEqual(case.target_id, 7)
        self.assertEqual(case.channel_id, 99)
        self.assertEqual(case.reason, "[AutoMod] Spam flood")
        self.assertIsNotNone(get_mod_store(bot).get_case(10, case.case_id))
        self.assertEqual(len(get_mod_store(bot).list_warnings(10, 7)), 1)
        conn.close()

    def test_utility_quote_and_timestamp_use_is_app(self):
        cog = Utility(SimpleNamespace())

        async def run():
            prefix_ctx = _ActionCtx(is_app=False)
            await Utility.quote.callback(cog, prefix_ctx, text=None, author=None)
            self.assertEqual(len(prefix_ctx.responses), 1)
            self.assertTrue(prefix_ctx.responses[0][1].get("ephemeral"))

            await Utility.timestamp.callback(cog, prefix_ctx, when="now", private=True)
            self.assertEqual(len(prefix_ctx.responses), 2)
            prefix_view = prefix_ctx.responses[1][1]["view"]
            self.assertFalse(_has_label(prefix_view.to_components(), "Post"))

            slash_ctx = _ActionCtx(is_app=True)
            await Utility.timestamp.callback(cog, slash_ctx, when="now", private=True)
            self.assertEqual(len(slash_ctx.responses), 1)
            slash_view = slash_ctx.responses[0][1]["view"]
            self.assertTrue(_has_label(slash_view.to_components(), "Post"))

        asyncio.run(run())

    def test_reminders_keep_undelivered_and_delete_delivered(self):
        async def run_failure():
            conn = sqlite3.connect(":memory:")
            bot = SimpleNamespace(
                db=SimpleNamespace(conn=conn),
                is_ready=lambda: True,
                get_user=lambda _uid: SimpleNamespace(send=_AsyncRecorder(error=_DummyHTTPException())),
                fetch_user=_AsyncRecorder(error=_DummyHTTPException()),
                get_channel=lambda _cid: None,
            )
            store = get_reminder_store(bot)
            store.create(user_id=7, channel_id=3, guild_id=1, note="Drink water", due_at=1)
            with mock.patch.object(Reminders._dispatch_due, "start"):
                cog = Reminders(bot)
            await cog._dispatch_due()
            self.assertEqual(len(store.list_for_user(7)), 1)
            conn.close()

        async def run_success():
            conn = sqlite3.connect(":memory:")
            sent = _AsyncRecorder()
            bot = SimpleNamespace(
                db=SimpleNamespace(conn=conn),
                is_ready=lambda: True,
                get_user=lambda _uid: SimpleNamespace(send=sent),
                fetch_user=_AsyncRecorder(error=_DummyHTTPException()),
                get_channel=lambda _cid: None,
            )
            store = get_reminder_store(bot)
            store.create(user_id=7, channel_id=3, guild_id=1, note="Drink water", due_at=1)
            with mock.patch.object(Reminders._dispatch_due, "start"):
                cog = Reminders(bot)
            await cog._dispatch_due()
            self.assertEqual(len(sent.calls), 1)
            self.assertEqual(store.list_for_user(7), [])
            conn.close()

        asyncio.run(run_failure())
        asyncio.run(run_success())

    def test_giveaway_reroll_rejects_active_giveaway(self):
        conn = sqlite3.connect(":memory:")
        bot = SimpleNamespace(db=SimpleNamespace(conn=conn))
        store = get_giveaway_store(bot)
        store.create(
            message_id=1,
            guild_id=10,
            channel_id=20,
            host_id=30,
            prize="Nitro",
            winner_count=1,
            ends_at=9999999999,
        )
        cog = Giveaways(bot)
        ctx = SimpleNamespace(guild=SimpleNamespace(id=10), deferred=False, responses=[])

        async def respond(*args, **kwargs):
            ctx.responses.append((args, kwargs))

        async def defer(*args, **kwargs):
            ctx.deferred = True

        ctx.respond = respond
        ctx.defer = defer

        asyncio.run(Giveaways.reroll.callback(cog, ctx, "1"))
        self.assertFalse(ctx.deferred)
        self.assertEqual(len(ctx.responses), 1)
        self.assertFalse(store.get(1).ended)
        conn.close()

    def test_ticket_panel_preserves_custom_state_when_tracked_late(self):
        async def run():
            conn = sqlite3.connect(":memory:")
            tracked = {}

            class FakeDB:
                def __init__(self):
                    self.conn = conn

                def is_view_tracked(self, message_id):
                    return message_id in tracked

                def track_view(self, message_id, channel_id, view_key, state):
                    tracked[message_id] = (channel_id, view_key, state)

            bot = SimpleNamespace(db=FakeDB())
            bot._ticket_store = TicketStore(conn)
            msg = SimpleNamespace(id=55, channel=SimpleNamespace(id=77), edit=_AsyncRecorder())
            interaction = SimpleNamespace(
                guild_id=1,
                message=msg,
                response=SimpleNamespace(send_modal=_AsyncRecorder()),
            )
            view = TicketPanelView(bot, title="Custom Title", description="Custom Body")
            await view._on_open(interaction)
            self.assertIn(55, tracked)
            self.assertEqual(
                tracked[55][2],
                {"title": "Custom Title", "description": "Custom Body"},
            )
            self.assertEqual(len(msg.edit.calls), 1)
            conn.close()

        asyncio.run(run())

    def test_restore_views_fetches_uncached_channel_and_keeps_on_http_error(self):
        class DummyView(ui.PersistentView):
            auto_register = False

            def build(self):
                btn = discord.ui.Button(label="Click", custom_id="aiko:test:btn")
                btn.callback = self._on_click
                self.add_item(discord.ui.ActionRow(btn))

            async def _on_click(self, interaction):
                return None

        class FakeDB:
            def __init__(self):
                self.untracked = []

            def get_live_views(self):
                return [(900, 500, DummyView.view_key(), {"channel_id": 500})]

            def untrack_view(self, message_id):
                self.untracked.append(message_id)

        class FakeMessage:
            def __init__(self):
                self.edits = []

            async def edit(self, **kwargs):
                self.edits.append(kwargs)

        class FakeChannel(discord.TextChannel):
            def __init__(self):
                self.guild = SimpleNamespace(id=1)
                self.message = FakeMessage()

            async def fetch_message(self, message_id):
                return self.message

        class FakeBot:
            def __init__(self):
                self.db = FakeDB()
                self.views = []
                self.channel = FakeChannel()
                self.fetch_error = None

            def get_channel(self, channel_id):
                return None

            async def fetch_channel(self, channel_id):
                if self.fetch_error is not None:
                    raise self.fetch_error
                return self.channel

            def add_view(self, view, message_id=None):
                self.views.append((view, message_id))

        async def run():
            bot = FakeBot()
            with mock.patch.dict(ui._REGISTRY, {DummyView.view_key(): DummyView}, clear=True):
                restored = await ui.restore_views(bot)
            self.assertEqual(restored, 1)
            self.assertEqual(bot.db.untracked, [])
            self.assertEqual(len(bot.channel.message.edits), 1)
            self.assertTrue(any(mid == 900 for _view, mid in bot.views))

            bot2 = FakeBot()
            bot2.fetch_error = _DummyHTTPException()
            with mock.patch.dict(ui._REGISTRY, {DummyView.view_key(): DummyView}, clear=True):
                restored = await ui.restore_views(bot2)
            self.assertEqual(restored, 0)
            self.assertEqual(bot2.db.untracked, [])

            class DummyNotFound(discord.NotFound):
                def __init__(self):
                    pass

            bot3 = FakeBot()
            bot3.fetch_error = DummyNotFound()
            with mock.patch.dict(ui._REGISTRY, {DummyView.view_key(): DummyView}, clear=True):
                restored = await ui.restore_views(bot3)
            self.assertEqual(restored, 0)
            self.assertEqual(bot3.db.untracked, [900])

        asyncio.run(run())

    def test_dev_sync_button_checks_current_guild(self):
        async def run():
            sync = _AsyncRecorder()
            bot = SimpleNamespace(
                debug_guilds=None,
                loader=SimpleNamespace(loaded=[], discover=lambda: {}),
                is_owner=_AsyncRecorder(result=True),
                sync_commands=sync,
            )
            view = ModulesView(bot, page_index=0)
            view.renew = _AsyncRecorder()
            interaction = SimpleNamespace(
                guild_id=55,
                user=SimpleNamespace(id=1),
                response=SimpleNamespace(defer=_AsyncRecorder()),
                message=None,
            )
            await view._on_sync(interaction)
            self.assertEqual(sync.calls[0][1]["check_guilds"], [55])

            sync.calls.clear()
            bot.debug_guilds = [1, 2]
            interaction2 = SimpleNamespace(
                guild_id=55,
                user=SimpleNamespace(id=1),
                response=SimpleNamespace(defer=_AsyncRecorder()),
                message=None,
            )
            await view._on_sync(interaction2)
            self.assertEqual(sync.calls[0][1]["check_guilds"], [])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
