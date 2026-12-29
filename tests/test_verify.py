import asyncio
import sqlite3
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from core import ui
from core.bot import Aiko
from modules.verify._store import (
    DEFAULT_ACCENT_COLOR,
    DEFAULT_BUTTON_LABEL,
    DEFAULT_BUTTON_STYLE,
    DEFAULT_LOCKDOWN_MESSAGE,
    MAX_BUTTON_LABEL,
    VerifyStore,
    clamp_button_label,
    is_http_url,
    normalize_question_answers,
    parse_accent_color,
    validate_button_style,
    validate_http_url,
    validate_mode,
    validate_non_negative_int,
)
from modules.verify._views import (
    MathVerifyModal,
    QuestionVerifyModal,
    RulesAgreeModal,
    VerifyButtonModal,
    VerifyCopyModal,
    VerifyGateView,
    VerifyMediaModal,
    VerifyQuestionModal,
    VerifySafetyModal,
    VerifySetupView,
    _grant_verified,
    get_verify_cooldowns,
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
    def __init__(self, rid: int, name: str, pos: int = 1, managed: bool = False):
        self.id = rid
        self.name = name
        self.position = pos
        self.managed = managed
        self.mention = f"<@&{rid}>"

    def __ge__(self, other):
        return self.position >= other.position

    def __lt__(self, other):
        return self.position < other.position


class _FakeMember(discord.Member):
    def __init__(
        self,
        uid: int = 42,
        *,
        roles: list | None = None,
        created_at: datetime | None = None,
        joined_at: datetime | None = None,
        manage_guild: bool = False,
    ):
        self._id = uid
        self._roles_list = list(roles or [])
        self._created_at = created_at or (datetime.now(UTC) - timedelta(days=90))
        self._joined_at = joined_at or (datetime.now(UTC) - timedelta(days=30))
        self._perms = SimpleNamespace(manage_guild=manage_guild)
        self._display_avatar = SimpleNamespace(url="https://example.com/avatar.png")

    @property
    def display_avatar(self):
        return self._display_avatar

    @property
    def id(self):
        return self._id

    @property
    def mention(self):
        return f"<@{self._id}>"

    @property
    def roles(self):
        return self._roles_list

    @property
    def created_at(self):
        return self._created_at

    @property
    def joined_at(self):
        return self._joined_at

    @property
    def guild_permissions(self):
        return self._perms

    def __str__(self):
        return f"user#{self._id}"

    async def add_roles(self, *rs, reason=None):
        for r in rs:
            if r not in self._roles_list:
                self._roles_list.append(r)

    async def remove_roles(self, *rs, reason=None):
        for r in rs:
            if r in self._roles_list:
                self._roles_list.remove(r)


class _FakeTextChannel(discord.TextChannel):
    def __init__(self, cid: int = 900):
        self.id = cid
        self.sent: list[dict] = []

    async def send(self, *args, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(id=123456, channel=self)


def _make_interaction(guild, member, *, data: dict | None = None):
    return SimpleNamespace(
        guild=guild,
        guild_id=guild.id if guild else None,
        user=member,
        data=data or {},
        response=SimpleNamespace(
            send_message=AsyncMock(),
            send_modal=AsyncMock(),
            edit_message=AsyncMock(),
            is_done=lambda: False,
        ),
    )


class VerifyCustomizationTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_store_roundtrip_all_fields(self):
        store = VerifyStore(self.conn)
        default_cfg = store.get(12345)
        self.assertEqual(default_cfg.resolved_accent(), DEFAULT_ACCENT_COLOR)
        self.assertEqual(DEFAULT_ACCENT_COLOR, ui.GREEN)

        updated = store.update(
            12345,
            verified_role_id=10,
            unverified_role_id=20,
            log_channel_id=30,
            mode="question",
            title="Welcome Gate",
            description="Read the rules and verify.",
            banner_url="https://example.com/banner.png",
            thumbnail_url="https://example.com/thumb.webp",
            accent_color=0xF47FFF,
            button_label="Unlock Server",
            button_emoji="✅",
            button_style="primary",
            min_account_age_days=14,
            min_join_age_minutes=20,
            verify_cooldown_seconds=45,
            question_prompt="What is the secret word in #rules?",
            question_answers=["  Starlight ", "starlight", "Moonbeam"],
            lockdown=True,
            lockdown_message="Raid protection active. Check back in 10 minutes.",
        )
        loaded = store.get(12345)
        self.assertEqual(loaded, updated)
        self.assertEqual(loaded.mode, "question")
        self.assertEqual(loaded.banner_url, "https://example.com/banner.png")
        self.assertEqual(loaded.thumbnail_url, "https://example.com/thumb.webp")
        self.assertEqual(loaded.accent_color, 0xF47FFF)
        self.assertEqual(loaded.resolved_accent(), 0xF47FFF)
        self.assertEqual(loaded.button_label, "Unlock Server")
        self.assertEqual(loaded.button_emoji, "✅")
        self.assertEqual(loaded.button_style, "primary")
        self.assertEqual(loaded.min_account_age_days, 14)
        self.assertEqual(loaded.min_join_age_minutes, 20)
        self.assertEqual(loaded.verify_cooldown_seconds, 45)
        self.assertEqual(loaded.question_prompt, "What is the secret word in #rules?")
        self.assertEqual(loaded.question_answers, ["Starlight", "Moonbeam"])
        self.assertTrue(loaded.has_question())
        self.assertTrue(loaded.check_answer("  STARLIGHT "))
        self.assertTrue(loaded.check_answer("moonbeam"))
        self.assertFalse(loaded.check_answer("sunbeam"))
        self.assertTrue(loaded.lockdown)
        self.assertEqual(loaded.lockdown_message, "Raid protection active. Check back in 10 minutes.")

        # Analytics round-trip & verified_count compatibility
        store.record_failure(12345)
        store.record_failure(12345)
        self.assertEqual(store.record_verified(12345, 777), 1)
        stats_cfg = store.get(12345)
        self.assertEqual(stats_cfg.verified_count, 1)
        self.assertEqual(stats_cfg.attempts, 3)
        self.assertEqual(stats_cfg.failures, 2)
        self.assertEqual(stats_cfg.successes, 1)

        # Clearing optional fields works cleanly
        cleared = store.update(
            12345,
            banner_url="",
            thumbnail_url="",
            accent_color=None,
            button_label="",
            button_emoji="",
            button_style=None,
            min_account_age_days=0,
            min_join_age_minutes=0,
            verify_cooldown_seconds=0,
            question_prompt="",
            question_answers=[],
            lockdown=False,
            lockdown_message="",
        )
        reloaded = store.get(12345)
        self.assertEqual(reloaded, cleared)
        self.assertEqual(reloaded.banner_url, "")
        self.assertEqual(reloaded.thumbnail_url, "")
        self.assertIsNone(reloaded.accent_color)
        self.assertEqual(reloaded.resolved_accent(), ui.GREEN)
        self.assertEqual(reloaded.button_label, DEFAULT_BUTTON_LABEL)
        self.assertEqual(reloaded.button_emoji, "")
        self.assertEqual(reloaded.button_style, DEFAULT_BUTTON_STYLE)
        self.assertEqual(reloaded.min_account_age_days, 0)
        self.assertEqual(reloaded.min_join_age_minutes, 0)
        self.assertEqual(reloaded.verify_cooldown_seconds, 0)
        self.assertEqual(reloaded.question_prompt, "")
        self.assertEqual(reloaded.question_answers, [])
        self.assertFalse(reloaded.has_question())
        self.assertFalse(reloaded.lockdown)
        self.assertEqual(reloaded.lockdown_message, DEFAULT_LOCKDOWN_MESSAGE)

    def test_migration_from_old_schema(self):
        # 1. Pre-round-1 8-column schema
        self.conn.executescript(
            """
            CREATE TABLE verify_config (
                guild_id           INTEGER PRIMARY KEY,
                verified_role_id   INTEGER,
                unverified_role_id INTEGER,
                log_channel_id     INTEGER,
                mode               TEXT NOT NULL DEFAULT 'button',
                title              TEXT NOT NULL DEFAULT 'Server Verification',
                description        TEXT NOT NULL DEFAULT 'Verify below to unlock full access to the server.',
                verified_count     INTEGER NOT NULL DEFAULT 0
            );
            INSERT INTO verify_config
                (guild_id, verified_role_id, unverified_role_id, log_channel_id, mode, title, description, verified_count)
            VALUES (99, 501, 502, 503, 'code', 'Legacy Gate', 'Old desc', 42);
            """
        )
        self.conn.commit()

        store = VerifyStore(self.conn)
        cfg = store.get(99)
        self.assertEqual(cfg.verified_role_id, 501)
        self.assertEqual(cfg.unverified_role_id, 502)
        self.assertEqual(cfg.log_channel_id, 503)
        self.assertEqual(cfg.mode, "code")
        self.assertEqual(cfg.title, "Legacy Gate")
        self.assertEqual(cfg.description, "Old desc")
        self.assertEqual(cfg.verified_count, 42)
        # Round-1 & round-2 fields default sanely
        self.assertEqual(cfg.banner_url, "")
        self.assertEqual(cfg.thumbnail_url, "")
        self.assertIsNone(cfg.accent_color)
        self.assertEqual(cfg.resolved_accent(), ui.GREEN)
        self.assertEqual(cfg.button_label, DEFAULT_BUTTON_LABEL)
        self.assertEqual(cfg.button_emoji, "")
        self.assertEqual(cfg.button_style, DEFAULT_BUTTON_STYLE)
        self.assertEqual(cfg.min_account_age_days, 0)
        self.assertEqual(cfg.min_join_age_minutes, 0)
        self.assertEqual(cfg.verify_cooldown_seconds, 0)
        self.assertEqual(cfg.question_prompt, "")
        self.assertEqual(cfg.question_answers, [])
        self.assertFalse(cfg.lockdown)
        self.assertEqual(cfg.lockdown_message, DEFAULT_LOCKDOWN_MESSAGE)
        self.assertEqual(cfg.attempts, 0)
        self.assertEqual(cfg.failures, 0)
        self.assertEqual(cfg.successes, 0)

        # Updating new fields on a migrated row persists cleanly
        store.update(
            99,
            banner_url="https://cdn.example.com/b.png",
            accent_color=0x38BDF8,
            min_account_age_days=7,
            min_join_age_minutes=15,
            verify_cooldown_seconds=30,
            mode="question",
            question_prompt="Favorite color?",
            question_answers=["cyan", "blue"],
            lockdown=True,
            lockdown_message="Paused for maintenance",
        )
        again = store.get(99)
        self.assertEqual(again.banner_url, "https://cdn.example.com/b.png")
        self.assertEqual(again.accent_color, 0x38BDF8)
        self.assertEqual(again.verified_count, 42)
        self.assertEqual(again.min_account_age_days, 7)
        self.assertEqual(again.min_join_age_minutes, 15)
        self.assertEqual(again.verify_cooldown_seconds, 30)
        self.assertEqual(again.mode, "question")
        self.assertEqual(again.question_answers, ["cyan", "blue"])
        self.assertTrue(again.lockdown)
        self.assertEqual(again.lockdown_message, "Paused for maintenance")

        # Re-opening store is idempotent
        store2 = VerifyStore(self.conn)
        self.assertEqual(store2.get(99).banner_url, "https://cdn.example.com/b.png")
        self.assertTrue(store2.get(99).lockdown)

        # 2. Pre-round-2 (14-column round-1) schema also migrates cleanly
        conn_r1 = sqlite3.connect(":memory:")
        try:
            conn_r1.executescript(
                """
                CREATE TABLE verify_config (
                    guild_id           INTEGER PRIMARY KEY,
                    verified_role_id   INTEGER,
                    unverified_role_id INTEGER,
                    log_channel_id     INTEGER,
                    mode               TEXT NOT NULL DEFAULT 'button',
                    title              TEXT NOT NULL DEFAULT 'Server Verification',
                    description        TEXT NOT NULL DEFAULT 'Verify below.',
                    verified_count     INTEGER NOT NULL DEFAULT 0,
                    banner_url         TEXT NOT NULL DEFAULT '',
                    thumbnail_url      TEXT NOT NULL DEFAULT '',
                    accent_color       INTEGER,
                    button_label       TEXT NOT NULL DEFAULT 'Verify Me',
                    button_emoji       TEXT NOT NULL DEFAULT '',
                    button_style       TEXT NOT NULL DEFAULT 'success'
                );
                INSERT INTO verify_config
                    (guild_id, verified_role_id, mode, verified_count, accent_color, button_label)
                VALUES (77, 800, 'rules', 12, 5793266, 'Enter');
                """
            )
            conn_r1.commit()
            store_r1 = VerifyStore(conn_r1)
            migrated = store_r1.get(77)
            self.assertEqual(migrated.verified_role_id, 800)
            self.assertEqual(migrated.mode, "rules")
            self.assertEqual(migrated.verified_count, 12)
            self.assertEqual(migrated.accent_color, 5793266)
            self.assertEqual(migrated.button_label, "Enter")
            self.assertEqual(migrated.min_account_age_days, 0)
            self.assertFalse(migrated.lockdown)
            self.assertEqual(migrated.attempts, 0)
        finally:
            conn_r1.close()

    def test_url_label_style_color_and_emoji_validation(self):
        # URLs
        self.assertEqual(validate_http_url(""), "")
        self.assertEqual(validate_http_url("   "), "")
        self.assertEqual(validate_http_url(None), "")
        self.assertEqual(validate_http_url("https://example.com/a.png"), "https://example.com/a.png")
        self.assertEqual(validate_http_url("http://cdn.example.org/img?x=1"), "http://cdn.example.org/img?x=1")
        self.assertTrue(is_http_url("https://example.com/a.png"))

        for bad in (
            "javascript:alert(1)",
            "ftp://example.com/a.png",
            "file:///etc/passwd",
            "data:image/png;base64,AAAA",
            "not-a-url",
            "https://",
            "https://example.com/has space.png",
            "https://example.com/" + "a" * 500,
        ):
            self.assertFalse(is_http_url(bad), f"expected False for {bad!r}")
            with self.assertRaises(ValueError, msg=f"expected ValueError for {bad!r}"):
                validate_http_url(bad)

        # Label clamping
        self.assertEqual(clamp_button_label(""), DEFAULT_BUTTON_LABEL)
        self.assertEqual(clamp_button_label("   "), DEFAULT_BUTTON_LABEL)
        self.assertEqual(len(clamp_button_label("X" * 150)), MAX_BUTTON_LABEL)

        # Button styles
        self.assertEqual(validate_button_style("primary"), "primary")
        self.assertEqual(validate_button_style("SECONDARY"), "secondary")
        self.assertEqual(validate_button_style("success"), "success")
        self.assertEqual(validate_button_style("danger"), "danger")
        self.assertEqual(validate_button_style(discord.ButtonStyle.primary), "primary")
        for bad_style in ("link", "premium", "rainbow", discord.ButtonStyle.link):
            with self.assertRaises(ValueError):
                validate_button_style(bad_style)

        # Mode validation
        for m in ("button", "rules", "code", "question", "QUESTION"):
            self.assertIn(validate_mode(m), ("button", "rules", "code", "question"))
        with self.assertRaises(ValueError):
            validate_mode("captcha")

        # Non-negative int validation
        self.assertEqual(validate_non_negative_int("", name="Age", maximum=365), 0)
        self.assertEqual(validate_non_negative_int("14", name="Age", maximum=365), 14)
        for bad_num in (-1, "-5", "abc", True, 999):
            with self.assertRaises(ValueError):
                validate_non_negative_int(bad_num, name="Age", maximum=365)

        # Question answers normalization
        self.assertEqual(
            normalize_question_answers("  Alpha, beta \n ALPHA\n,  gamma  "),
            ["Alpha", "beta", "gamma"],
        )

        # Accent color parsing
        self.assertEqual(parse_accent_color("#5865F2"), 0x5865F2)
        self.assertEqual(parse_accent_color("fff"), 0xFFFFFF)
        self.assertEqual(parse_accent_color("rgb(88, 101, 242)"), 0x5865F2)
        self.assertEqual(parse_accent_color(0x000000), 0x000000)
        self.assertIsNone(parse_accent_color(""))
        self.assertIsNone(parse_accent_color("clear"))
        with self.assertRaises(ValueError):
            parse_accent_color("#ZZZZZZ")
        with self.assertRaises(ValueError):
            parse_accent_color(0x1000000)

        # Safe emoji
        self.assertEqual(parse_safe_emoji("✅"), "✅")
        self.assertIsInstance(parse_safe_emoji("<:check:123456789012345678>"), discord.PartialEmoji)
        self.assertIsNone(parse_safe_emoji("invalid_emoji"))

        # Store rejects invalid values
        store = VerifyStore(self.conn)
        with self.assertRaises(ValueError):
            store.update(1, banner_url="javascript:evil()")
        with self.assertRaises(ValueError):
            store.update(1, button_style="link")
        with self.assertRaises(ValueError):
            store.update(1, mode="invalid")
        with self.assertRaises(ValueError):
            store.update(1, min_account_age_days=-3)

    def test_gate_and_setup_views_with_and_without_media(self):
        async def _run():
            bot = Aiko()
            try:
                bot.loader.load_all()
                # Use isolated in-memory SQLite store so tests never touch data/aiko.db
                store = VerifyStore(self.conn)
                bot._verify_store = store

                # 1. Default / no media — accent must be consistent across store, gate, setup, and preview
                store.update(1, verified_role_id=100)
                cfg_default = store.get(1)
                self.assertEqual(cfg_default.resolved_accent(), ui.GREEN)

                gate_plain = VerifyGateView(bot, guild_id=1)
                self.assertTrue(gate_plain.is_persistent())
                plain_payload = gate_plain.to_components()
                self.assertLessEqual(_count_nodes(plain_payload), discord.ui.DesignerView.MAX_ITEMS)
                self.assertEqual(plain_payload[0]["accent_color"], ui.GREEN)
                # No MediaGallery (type 12) and no Thumbnail (type 11) when guild icon absent
                plain_types = [c["type"] for c in _walk_components(plain_payload)]
                self.assertNotIn(12, plain_types)
                self.assertNotIn(11, plain_types)

                setup_default = VerifySetupView(bot, guild_id=1)
                self.assertTrue(setup_default.is_persistent())
                setup_default_payload = setup_default.to_components()
                self.assertLessEqual(_count_nodes(setup_default_payload), discord.ui.DesignerView.MAX_ITEMS)
                self.assertEqual(setup_default_payload[0]["accent_color"], ui.GREEN)

                admin_guild = SimpleNamespace(id=1)
                admin_member = _FakeMember(1, manage_guild=True)
                preview_inter = _make_interaction(admin_guild, admin_member)
                await setup_default._on_preview(preview_inter)
                preview_view = preview_inter.response.send_message.call_args.kwargs["view"]
                self.assertEqual(preview_view.to_components()[0]["accent_color"], ui.GREEN)

                # 2. Full media + custom accent + custom button
                store.update(
                    1,
                    banner_url="https://example.com/banner.png",
                    thumbnail_url="https://example.com/thumb.png",
                    accent_color=0x38BDF8,
                    button_label="Enter Server",
                    button_emoji="✅",
                    button_style="primary",
                )
                gate_media = VerifyGateView(bot, guild_id=1)
                self.assertTrue(gate_media.is_persistent())
                media_payload = gate_media.to_components()
                self.assertLessEqual(_count_nodes(media_payload), discord.ui.DesignerView.MAX_ITEMS)
                self.assertEqual(media_payload[0]["accent_color"], 0x38BDF8)

                comps = list(_walk_components(media_payload))
                comp_types = [c["type"] for c in comps]
                self.assertIn(12, comp_types)  # MediaGallery present
                self.assertIn(11, comp_types)  # Thumbnail present
                btn_node = next(c for c in comps if c.get("custom_id") == "aiko:verify:go")
                self.assertEqual(btn_node["label"], "Enter Server")
                self.assertEqual(btn_node["style"], discord.ButtonStyle.primary.value)
                self.assertEqual(btn_node["emoji"]["name"], "✅")

                # 3. Corrupted non-http URL directly in DB is silently ignored on render
                self.conn.execute(
                    "UPDATE verify_config SET banner_url = 'ftp://bad', thumbnail_url = 'javascript:x' WHERE guild_id = 1"
                )
                self.conn.commit()
                gate_safe = VerifyGateView(bot, guild_id=1)
                safe_types = [c["type"] for c in _walk_components(gate_safe.to_components())]
                self.assertNotIn(12, safe_types)
                self.assertNotIn(11, safe_types)

                # 4. Setup view stays persistent and well under 40 nodes
                setup_view = VerifySetupView(bot, guild_id=1)
                self.assertTrue(setup_view.is_persistent())
                self.assertLessEqual(_count_nodes(setup_view.to_components()), discord.ui.DesignerView.MAX_ITEMS)

                # 5. Media modal rejects invalid URL with ephemeral error (no DB write)
                store.update(1, banner_url="", thumbnail_url="")
                modal = VerifyMediaModal(bot, guild_id=1, parent=setup_view)
                modal.thumb_in._input_value = "not-a-valid-url"
                modal.banner_in._input_value = ""
                modal.color_in._selected_value = "default"
                modal.hex_in._input_value = ""
                inter = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await modal.callback(inter)
                inter.response.send_message.assert_awaited_once()
                self.assertTrue(inter.response.send_message.call_args.kwargs.get("ephemeral"))
                self.assertEqual(store.get(1).thumbnail_url, "")

                # 6. Media modal rejects non-image uploaded banner with ephemeral error
                modal_bad_up = VerifyMediaModal(bot, guild_id=1, parent=setup_view)
                modal_bad_up.thumb_in._input_value = ""
                modal_bad_up.banner_in._input_value = ""
                modal_bad_up.banner_up._attachments = [
                    SimpleNamespace(url="https://cdn.discordapp.com/attachments/1/2/doc.pdf", content_type="application/pdf")
                ]
                modal_bad_up.color_in._selected_value = "default"
                modal_bad_up.hex_in._input_value = ""
                inter_bad_up = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await modal_bad_up.callback(inter_bad_up)
                inter_bad_up.response.send_message.assert_awaited_once()
                self.assertTrue(inter_bad_up.response.send_message.call_args.kwargs.get("ephemeral"))
                self.assertEqual(store.get(1).banner_url, "")

                # 7. Media modal accepts valid image upload + custom hex color and renews setup view
                modal_ok = VerifyMediaModal(bot, guild_id=1, parent=setup_view)
                modal_ok.thumb_in._input_value = "https://example.com/t.png"
                modal_ok.banner_in._input_value = ""
                modal_ok.banner_up._attachments = [
                    SimpleNamespace(url="https://cdn.discordapp.com/attachments/1/2/banner.png", content_type="image/png")
                ]
                modal_ok.color_in._selected_value = "default"
                modal_ok.hex_in._input_value = "#FF77AA"
                inter_ok = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await modal_ok.callback(inter_ok)
                inter_ok.response.edit_message.assert_awaited_once()
                saved = store.get(1)
                self.assertEqual(saved.thumbnail_url, "https://example.com/t.png")
                self.assertEqual(saved.banner_url, "https://cdn.discordapp.com/attachments/1/2/banner.png")
                self.assertEqual(saved.accent_color, 0xFF77AA)

                # 8. Button modal rejects invalid emoji with ephemeral error
                btn_modal = VerifyButtonModal(bot, guild_id=1, parent=setup_view)
                btn_modal.label_in._input_value = "Verify Now"
                btn_modal.emoji_in._input_value = "not_an_emoji"
                btn_modal.style_in._selected_value = "danger"
                inter2 = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await btn_modal.callback(inter2)
                inter2.response.send_message.assert_awaited_once()
                self.assertTrue(inter2.response.send_message.call_args.kwargs.get("ephemeral"))

                # 9. Button modal clamps long label and saves valid emoji + style
                btn_modal_ok = VerifyButtonModal(bot, guild_id=1, parent=setup_view)
                btn_modal_ok.label_in._input_value = "V" * 120
                btn_modal_ok.emoji_in._input_value = "🛡️"
                btn_modal_ok.style_in._selected_value = "danger"
                inter3 = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await btn_modal_ok.callback(inter3)
                inter3.response.edit_message.assert_awaited_once()
                saved_btn = store.get(1)
                self.assertEqual(len(saved_btn.button_label), MAX_BUTTON_LABEL)
                self.assertEqual(saved_btn.button_emoji, "🛡️")
                self.assertEqual(saved_btn.button_style, "danger")

                # 10. Copy modal supports all 4 modes including 'question'
                copy_modal = VerifyCopyModal(bot, guild_id=1, parent=setup_view)
                mode_values = [opt.value for opt in copy_modal.mode_in.options]
                self.assertEqual(mode_values, ["button", "rules", "code", "question"])
                copy_modal.title_in._input_value = "Guard Gate"
                copy_modal.desc_in._input_value = "Answer to enter."
                copy_modal.mode_in._selected_value = "question"
                inter_copy = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await copy_modal.callback(inter_copy)
                inter_copy.response.edit_message.assert_awaited_once()
                self.assertEqual(store.get(1).mode, "question")

                # 11. Safety modal validates ints and saves thresholds + lockdown message
                bad_safety = VerifySafetyModal(bot, guild_id=1, parent=setup_view)
                bad_safety.account_age_in._input_value = "-5"
                bad_safety.join_age_in._input_value = "10"
                bad_safety.cooldown_in._input_value = "30"
                bad_safety.lockdown_msg_in._input_value = "Locked"
                inter_bad_s = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await bad_safety.callback(inter_bad_s)
                inter_bad_s.response.send_message.assert_awaited_once()
                self.assertEqual(store.get(1).min_account_age_days, 0)

                ok_safety = VerifySafetyModal(bot, guild_id=1, parent=setup_view)
                ok_safety.account_age_in._input_value = "7"
                ok_safety.join_age_in._input_value = "15"
                ok_safety.cooldown_in._input_value = "45"
                ok_safety.lockdown_msg_in._input_value = "Raid shield active!"
                inter_ok_s = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await ok_safety.callback(inter_ok_s)
                inter_ok_s.response.edit_message.assert_awaited_once()
                saved_s = store.get(1)
                self.assertEqual(saved_s.min_account_age_days, 7)
                self.assertEqual(saved_s.min_join_age_minutes, 15)
                self.assertEqual(saved_s.verify_cooldown_seconds, 45)
                self.assertEqual(saved_s.lockdown_message, "Raid shield active!")

                # 12. Question modal rejects half-configured prompt/answers and saves valid pair without exposing answers
                bad_q = VerifyQuestionModal(bot, guild_id=1, parent=setup_view)
                bad_q.prompt_in._input_value = "What is the password?"
                bad_q.answers_in._input_value = ""
                inter_bad_q = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await bad_q.callback(inter_bad_q)
                inter_bad_q.response.send_message.assert_awaited_once()
                self.assertEqual(store.get(1).question_prompt, "")

                ok_q = VerifyQuestionModal(bot, guild_id=1, parent=setup_view)
                ok_q.prompt_in._input_value = "What is the secret word?"
                ok_q.answers_in._input_value = "sakura, blossom"
                inter_ok_q = SimpleNamespace(
                    response=SimpleNamespace(send_message=AsyncMock(), edit_message=AsyncMock(), is_done=lambda: False)
                )
                await ok_q.callback(inter_ok_q)
                inter_ok_q.response.edit_message.assert_awaited_once()
                self.assertEqual(store.get(1).question_answers, ["sakura", "blossom"])

                # Setup summary shows analytics and gate config, never raw answers
                store.record_failure(1)
                store.record_verified(1, 500)
                setup_after = VerifySetupView(bot, guild_id=1)
                setup_text = _extract_text(setup_after)
                self.assertIn("2 attempts", setup_text)
                self.assertIn("1 passed", setup_text)
                self.assertIn("1 failed", setup_text)
                self.assertIn("Account ≥ 7d", setup_text)
                self.assertIn("Join ≥ 15m", setup_text)
                self.assertIn("Cooldown 45s", setup_text)
                self.assertNotIn("sakura", setup_text.lower())
                self.assertNotIn("blossom", setup_text.lower())

                # 13. Lockdown toggle flips state and renders distinct lockdown gate panel
                lock_inter = _make_interaction(admin_guild, admin_member)
                await setup_after._on_lockdown(lock_inter)
                lock_inter.response.edit_message.assert_awaited_once()
                self.assertTrue(store.get(1).lockdown)

                locked_gate = VerifyGateView(bot, guild_id=1)
                self.assertTrue(locked_gate.is_persistent())
                locked_payload = locked_gate.to_components()
                self.assertLessEqual(_count_nodes(locked_payload), discord.ui.DesignerView.MAX_ITEMS)
                self.assertEqual(locked_payload[0]["accent_color"], ui.RED)
                locked_text = _extract_text(locked_gate)
                self.assertIn("Verification Locked", locked_text)
                self.assertIn("Raid shield active!", locked_text)
                locked_btn = next(
                    c for c in _walk_components(locked_payload) if c.get("custom_id") == "aiko:verify:go"
                )
                self.assertEqual(locked_btn["style"], discord.ButtonStyle.danger.value)
                self.assertEqual(locked_btn["label"], "Verification Locked")
            finally:
                for cog in list(bot.cogs.values()):
                    cog.cog_unload()
                bot.db.close()

        asyncio.run(_run())

    def test_enforcement_order_and_advanced_gates(self):
        async def _run():
            bot = SimpleNamespace(
                db=SimpleNamespace(conn=self.conn),
                get_guild=lambda gid: None,
            )
            store = VerifyStore(self.conn)
            bot._verify_store = store
            cooldowns = get_verify_cooldowns(bot)

            r_top = _FakeRole(999, "BotTop", pos=50)
            r_ver = _FakeRole(100, "Verified", pos=10)
            r_unv = _FakeRole(101, "Unverified", pos=5)
            log_ch = _FakeTextChannel(800)
            roles = {100: r_ver, 101: r_unv}

            guild = SimpleNamespace(
                id=55,
                name="Aiko Guild",
                me=SimpleNamespace(top_role=r_top),
                get_role=lambda rid: roles.get(rid),
                get_channel=lambda cid: log_ch if cid == 800 else None,
                icon=None,
            )

            store.update(
                55,
                verified_role_id=100,
                unverified_role_id=101,
                log_channel_id=800,
                mode="question",
                min_account_age_days=7,
                min_join_age_minutes=30,
                verify_cooldown_seconds=60,
                question_prompt="What is the hidden keyword in #rules?",
                question_answers=["Secret Word", "Backup"],
                lockdown=True,
                lockdown_message="Anti-raid lockdown is active.",
            )

            now = datetime.now(UTC)
            # Member who violates EVERY gate simultaneously:
            # lockdown=ON, already has r_ver, created 1 day ago, joined 1 minute ago, and on cooldown
            member = _FakeMember(
                777,
                roles=[r_ver, r_unv],
                created_at=now - timedelta(days=1),
                joined_at=now - timedelta(minutes=1),
            )
            cooldowns.mark(55, 777)

            gate = VerifyGateView(bot, guild_id=55)

            # 1. LOCKDOWN must fire FIRST (even before already verified / age / join / cooldown)
            inter1 = _make_interaction(guild, member)
            await gate._on_verify(inter1)
            inter1.response.send_modal.assert_not_awaited()
            msg1 = _extract_text(inter1.response.send_message.call_args.kwargs["view"])
            self.assertIn("Anti-raid lockdown is active.", msg1)
            self.assertEqual(store.get(55).failures, 1)

            # 2. Disable lockdown -> ALREADY VERIFIED must fire BEFORE account age / join age / cooldown
            store.update(55, lockdown=False)
            inter2 = _make_interaction(guild, member)
            await gate._on_verify(inter2)
            inter2.response.send_modal.assert_not_awaited()
            msg2 = _extract_text(inter2.response.send_message.call_args.kwargs["view"])
            self.assertIn("already verified", msg2.lower())
            self.assertEqual(store.get(55).failures, 1)  # already-verified is not counted as failure

            # 3. Remove verified role -> ACCOUNT AGE must fire BEFORE join age / cooldown
            member._roles_list.remove(r_ver)
            inter3 = _make_interaction(guild, member)
            await gate._on_verify(inter3)
            inter3.response.send_modal.assert_not_awaited()
            msg3 = _extract_text(inter3.response.send_message.call_args.kwargs["view"])
            self.assertIn("7 days", msg3)
            self.assertEqual(store.get(55).failures, 2)

            # 4. Satisfy account age -> JOIN AGE must fire BEFORE cooldown
            member._created_at = now - timedelta(days=30)
            inter4 = _make_interaction(guild, member)
            await gate._on_verify(inter4)
            inter4.response.send_modal.assert_not_awaited()
            msg4 = _extract_text(inter4.response.send_message.call_args.kwargs["view"])
            self.assertIn("30 minutes", msg4)
            self.assertEqual(store.get(55).failures, 3)

            # 5. Satisfy join age -> COOLDOWN must fire BEFORE mode check (no modal opens)
            member._joined_at = now - timedelta(hours=2)
            inter5 = _make_interaction(guild, member)
            await gate._on_verify(inter5)
            inter5.response.send_modal.assert_not_awaited()
            msg5 = _extract_text(inter5.response.send_message.call_args.kwargs["view"])
            self.assertIn("wait", msg5.lower())
            self.assertEqual(store.get(55).failures, 4)

            # 6. Expire cooldown -> MODE CHECK runs and opens QuestionVerifyModal
            cooldowns.clear(55, 777)
            inter6 = _make_interaction(guild, member)
            await gate._on_verify(inter6)
            inter6.response.send_modal.assert_awaited_once()
            q_modal = inter6.response.send_modal.call_args.args[0]
            self.assertIsInstance(q_modal, QuestionVerifyModal)

            # 7. Wrong answer in QuestionVerifyModal -> ephemeral refusal, failure tracked, cooldown applied
            q_modal.ans._input_value = "wrong guess"
            inter7 = _make_interaction(guild, member)
            await q_modal.callback(inter7)
            msg7 = _extract_text(inter7.response.send_message.call_args.kwargs["view"])
            self.assertIn("incorrect", msg7.lower())
            self.assertNotIn("secret word", msg7.lower())
            self.assertNotIn(r_ver, member.roles)
            self.assertEqual(store.get(55).failures, 5)
            self.assertGreater(cooldowns.remaining(55, 777, 60), 0)

            # Immediate retry hits cooldown before reopening modal
            inter7b = _make_interaction(guild, member)
            await gate._on_verify(inter7b)
            inter7b.response.send_modal.assert_not_awaited()
            self.assertIn("wait", _extract_text(inter7b.response.send_message.call_args.kwargs["view"]).lower())
            self.assertEqual(store.get(55).failures, 6)

            # 8. Clear cooldown and submit trimmed, case-insensitive answer -> grants role, removes unverified, logs without leaking answer
            cooldowns.clear(55, 777)
            q_modal2 = QuestionVerifyModal(bot, store.get(55))
            q_modal2.ans._input_value = "  sEcReT wOrD  "
            inter8 = _make_interaction(guild, member)
            await q_modal2.callback(inter8)
            self.assertIn(r_ver, member.roles)
            self.assertNotIn(r_unv, member.roles)
            stats = store.get(55)
            self.assertEqual(stats.verified_count, 1)
            self.assertEqual(stats.successes, 1)
            self.assertEqual(stats.failures, 6)
            self.assertEqual(stats.attempts, 7)
            # Log channel message sent and does NOT contain question answers
            self.assertEqual(len(log_ch.sent), 1)
            log_text = _extract_text(log_ch.sent[0]["view"])
            self.assertNotIn("secret word", log_text.lower())
            self.assertNotIn("backup", log_text.lower())

        asyncio.run(_run())

    def test_code_rules_and_direct_button_grant_paths(self):
        async def _run():
            bot = SimpleNamespace(
                db=SimpleNamespace(conn=self.conn),
                get_guild=lambda gid: None,
            )
            store = VerifyStore(self.conn)
            bot._verify_store = store
            cooldowns = get_verify_cooldowns(bot)

            r_top = _FakeRole(999, "BotTop", pos=50)
            r_ver = _FakeRole(200, "Verified", pos=10)
            guild = SimpleNamespace(
                id=66,
                name="Test Guild",
                me=SimpleNamespace(top_role=r_top),
                get_role=lambda rid: r_ver if rid == 200 else None,
                get_channel=lambda cid: None,
                icon=None,
            )

            # Math ('code') mode wrong attempt triggers cooldown + failure; right attempt grants
            store.update(66, verified_role_id=200, mode="code", verify_cooldown_seconds=30)
            m_code = _FakeMember(11)
            math_modal = MathVerifyModal(bot, store.get(66))
            math_modal.ans._input_value = "99999"
            inter_bad = _make_interaction(guild, m_code)
            await math_modal.callback(inter_bad)
            self.assertNotIn(r_ver, m_code.roles)
            self.assertEqual(store.get(66).failures, 1)
            self.assertGreater(cooldowns.remaining(66, 11, 30), 0)

            cooldowns.clear(66, 11)
            math_modal.ans._input_value = math_modal.expected
            inter_ok = _make_interaction(guild, m_code)
            await math_modal.callback(inter_ok)
            self.assertIn(r_ver, m_code.roles)
            self.assertEqual(store.get(66).successes, 1)

            # Rules mode refusal triggers cooldown + failure; agreement grants
            store.update(66, mode="rules")
            m_rules = _FakeMember(12)
            rules_modal = RulesAgreeModal(bot, store.get(66))
            rules_modal.pledge._selected_value = "no"
            rules_modal.agree._value = False
            inter_r_bad = _make_interaction(guild, m_rules)
            await rules_modal.callback(inter_r_bad)
            self.assertNotIn(r_ver, m_rules.roles)
            self.assertEqual(store.get(66).failures, 2)
            self.assertGreater(cooldowns.remaining(66, 12, 30), 0)

            cooldowns.clear(66, 12)
            rules_modal.pledge._selected_value = "yes"
            rules_modal.agree._value = True
            inter_r_ok = _make_interaction(guild, m_rules)
            await rules_modal.callback(inter_r_ok)
            self.assertIn(r_ver, m_rules.roles)
            self.assertEqual(store.get(66).successes, 2)

            # Direct _grant_verified enforces account age, join age, lockdown, and cooldown too
            store.update(66, mode="button", min_account_age_days=5, min_join_age_minutes=10, lockdown=False)
            now = datetime.now(UTC)
            m_new = _FakeMember(13, created_at=now - timedelta(days=1), joined_at=now - timedelta(minutes=1))
            inter_age = _make_interaction(guild, m_new)
            await _grant_verified(bot, inter_age, store.get(66), now_utc=now, now_mono=100.0)
            self.assertNotIn(r_ver, m_new.roles)
            self.assertIn("5 days", _extract_text(inter_age.response.send_message.call_args.kwargs["view"]))

            m_new._created_at = now - timedelta(days=10)
            inter_join = _make_interaction(guild, m_new)
            await _grant_verified(bot, inter_join, store.get(66), now_utc=now, now_mono=100.0)
            self.assertNotIn(r_ver, m_new.roles)
            self.assertIn("10 minutes", _extract_text(inter_join.response.send_message.call_args.kwargs["view"]))

            m_new._joined_at = now - timedelta(minutes=20)
            inter_pass = _make_interaction(guild, m_new)
            await _grant_verified(bot, inter_pass, store.get(66), now_utc=now, now_mono=100.0)
            self.assertIn(r_ver, m_new.roles)
            # If role is removed within cooldown window, direct grant blocks on cooldown
            m_new._roles_list.remove(r_ver)
            inter_cd = _make_interaction(guild, m_new)
            await _grant_verified(bot, inter_cd, store.get(66), now_utc=now, now_mono=105.0)
            self.assertNotIn(r_ver, m_new.roles)
            self.assertIn("wait", _extract_text(inter_cd.response.send_message.call_args.kwargs["view"]).lower())

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
