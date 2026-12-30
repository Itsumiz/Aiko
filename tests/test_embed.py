import asyncio
import json
import sqlite3
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from core.bot import Aiko
from modules.embed._store import (
    MAX_CONTENT,
    MAX_DESCRIPTION,
    MAX_FIELD_NAME,
    MAX_FIELD_VALUE,
    MAX_FIELDS,
    MAX_FOOTER,
    MAX_IMPORT_BYTES,
    MAX_TITLE,
    MAX_TOTAL_EMBED_CHARS,
    MAX_UNDO_DEPTH,
    SCHEMA_VERSION,
    STARTER_TEMPLATES,
    EmbedDraft,
    EmbedField,
    EmbedStore,
    StudioSessionStore,
    apply_variables_to_draft,
    export_embed_dict,
    export_embed_json,
    get_starter_template,
    import_embed_json,
    parse_color_value,
    parse_message_link,
    substitute_variables,
    validate_embed_draft,
    validate_http_url,
)
from modules.embed._views import (
    ClassicEmbedStudioView,
    CV2EmbedStudioView,
    build_classic_payload,
    build_cv2_container,
    build_cv2_view,
    build_export_payload,
    build_studio_response,
    build_variables_guide_view,
    draft_from_discord_message,
    edit_existing_message,
    send_embed_to_channel,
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


def _total_cv2_text_chars(view: discord.ui.DesignerView) -> int:
    return sum(
        len(c["content"])
        for c in _walk_components(view.to_components())
        if isinstance(c.get("content"), str)
    )


class _FakeMember(discord.Member):
    def __init__(self, uid: int = 42, *, manage_guild: bool = True, display_name: str = "Kaity"):
        self._id = uid
        self._display_name = display_name
        self._perms = SimpleNamespace(manage_guild=manage_guild)

    @property
    def id(self):
        return self._id

    @property
    def mention(self):
        return f"<@{self._id}>"

    @property
    def display_name(self):
        return self._display_name

    @property
    def name(self):
        return self._display_name.lower()

    @property
    def guild_permissions(self):
        return self._perms


class EmbedBuilderTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")

    def tearDown(self):
        self.conn.close()

    def test_store_roundtrip_crud_and_sent_registry(self):
        store = EmbedStore(self.conn)
        draft = EmbedDraft(
            content="Heads up {user}!",
            title="Server Rules",
            description="Follow the rules in {server}.",
            color=0x57F287,
            author_name="Staff Team",
            author_icon_url="https://example.com/author.png",
            footer_text="Updated {date}",
            footer_icon_url="https://example.com/footer.png",
            thumbnail_url="https://example.com/thumb.png",
            image_url="https://example.com/banner.png",
            timestamp=True,
            fields=[
                EmbedField("Rule 1", "Be kind", True),
                EmbedField("Rule 2", "No spam", False),
            ],
            render_mode="cv2",
            components=[{"type": "button", "label": "Acknowledge", "action": "reserved"}],
        )

        saved = store.save(10, "Server Rules", draft, user_id=7, now=1000)
        self.assertEqual(saved.name, "server rules")
        self.assertEqual(saved.display_name, "Server Rules")
        self.assertEqual(saved.draft.render_mode, "cv2")
        self.assertEqual(len(saved.draft.fields), 2)
        self.assertEqual(saved.draft.components, [{"type": "button", "label": "Acknowledge", "action": "reserved"}])

        # Case-insensitive lookup
        fetched = store.get(10, "  server   rules ")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched.draft.title, "Server Rules")
        self.assertEqual(fetched.draft.author_icon_url, "https://example.com/author.png")

        # Duplicate + collision guard
        dup = store.duplicate(10, "Server Rules", "Rules v2", user_id=8, now=1005)
        self.assertEqual(dup.display_name, "Rules v2")
        self.assertEqual(dup.draft.components, draft.components)
        with self.assertRaisesRegex(ValueError, "already exists"):
            store.duplicate(10, "Server Rules", "rules v2")

        # Rename + collision guard
        with self.assertRaisesRegex(ValueError, "already exists"):
            store.rename(10, "Server Rules", "Rules v2")
        renamed = store.rename(10, "Server Rules", "Community Rules", user_id=9, now=1010)
        self.assertEqual(renamed.display_name, "Community Rules")
        self.assertIsNone(store.get(10, "Server Rules"))
        self.assertEqual([s.display_name for s in store.list_saved(10)], ["Community Rules", "Rules v2"])

        # Delete
        self.assertTrue(store.delete(10, "Rules v2"))
        self.assertFalse(store.delete(10, "Rules v2"))

        # Sent messages registry
        rec = store.record_sent(10, 200, 9001, draft, template_name="Community Rules", user_id=7, now=2000)
        self.assertEqual(rec.message_id, 9001)
        self.assertEqual(rec.render_mode, "cv2")
        self.assertEqual(rec.template_name, "Community Rules")

        draft.title = "Updated Server Rules"
        updated_rec = store.update_sent(10, 9001, draft, user_id=8, now=2050)
        self.assertIsNotNone(updated_rec)
        self.assertEqual(updated_rec.title, "Updated Server Rules")
        self.assertEqual(updated_rec.draft.title, "Updated Server Rules")
        self.assertEqual(len(store.list_sent(10)), 1)
        self.assertTrue(store.delete_sent(10, 9001))
        self.assertIsNone(store.get_sent(10, 9001))

    def test_store_migration_from_minimal_legacy_schema(self):
        # Create minimal pre-migration tables missing newer columns
        self.conn.executescript(
            """
            CREATE TABLE embed_templates (
                guild_id INTEGER NOT NULL,
                name     TEXT NOT NULL,
                payload  TEXT NOT NULL,
                PRIMARY KEY (guild_id, name)
            );
            INSERT INTO embed_templates (guild_id, name, payload)
            VALUES (5, 'rules', '{"title": "Legacy Rules", "description": "Stay cool"}');

            CREATE TABLE embed_sent_messages (
                message_id INTEGER PRIMARY KEY,
                guild_id   INTEGER NOT NULL,
                channel_id INTEGER NOT NULL
            );
            INSERT INTO embed_sent_messages (message_id, guild_id, channel_id)
            VALUES (555, 5, 77);
            """
        )
        self.conn.commit()

        # Run twice to verify idempotency
        store = EmbedStore(self.conn)
        store = EmbedStore(self.conn)

        tpl_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(embed_templates)").fetchall()}
        for col in ("display_name", "render_mode", "components", "created_by", "updated_by", "created_at", "updated_at"):
            self.assertIn(col, tpl_cols)

        sent_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(embed_sent_messages)").fetchall()}
        for col in ("template_name", "title", "render_mode", "payload", "sent_by", "sent_at", "updated_at"):
            self.assertIn(col, sent_cols)

        loaded = store.get(5, "rules")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.display_name, "rules")
        self.assertEqual(loaded.draft.title, "Legacy Rules")
        self.assertEqual(loaded.draft.render_mode, "classic")

        sent = store.get_sent(5, 555)
        self.assertIsNotNone(sent)
        self.assertEqual(sent.channel_id, 77)

    def test_validation_limits_and_urls_and_colors(self):
        # Valid baseline
        self.assertEqual(validate_embed_draft(EmbedDraft(title="Hello", description="World")), [])

        # Empty embed rejected
        self.assertTrue(validate_embed_draft(EmbedDraft(content="", title="", description="")))

        # Individual Discord limits
        self.assertTrue(validate_embed_draft(EmbedDraft(title="a" * (MAX_TITLE + 1))))
        self.assertTrue(validate_embed_draft(EmbedDraft(description="a" * (MAX_DESCRIPTION + 1))))
        self.assertTrue(validate_embed_draft(EmbedDraft(content="a" * (MAX_CONTENT + 1))))
        self.assertTrue(validate_embed_draft(EmbedDraft(footer_text="a" * (MAX_FOOTER + 1))))
        self.assertTrue(validate_embed_draft(EmbedDraft(author_name="a" * 257)))

        # Fields limits
        too_many = [EmbedField(f"F{i}", "ok") for i in range(MAX_FIELDS + 1)]
        self.assertTrue(validate_embed_draft(EmbedDraft(title="Hi", fields=too_many)))
        self.assertTrue(validate_embed_draft(EmbedDraft(title="Hi", fields=[EmbedField("a" * (MAX_FIELD_NAME + 1), "ok")])))
        self.assertTrue(validate_embed_draft(EmbedDraft(title="Hi", fields=[EmbedField("ok", "a" * (MAX_FIELD_VALUE + 1))])))
        self.assertTrue(validate_embed_draft(EmbedDraft(title="Hi", fields=[EmbedField("   ", "ok")])))
        self.assertTrue(validate_embed_draft(EmbedDraft(title="Hi", fields=[EmbedField("ok", "   ")])))

        # Total 6000-char limit (each piece individually valid, sum > 6000)
        heavy_fields = [EmbedField("Field", "x" * 1000) for _ in range(3)]
        over_total = EmbedDraft(
            title="Title",
            description="d" * 3100,
            fields=heavy_fields,
        )
        self.assertGreater(over_total.embed_char_total(), MAX_TOTAL_EMBED_CHARS)
        self.assertTrue(any("6000" in e for e in validate_embed_draft(over_total)))

        # URLs
        self.assertEqual(validate_http_url("https://example.com/a.png"), "https://example.com/a.png")
        self.assertEqual(validate_http_url("http://cdn.example.org/img.webp"), "http://cdn.example.org/img.webp")
        self.assertEqual(validate_http_url("   "), "")
        for bad_url in (
            "javascript:alert(1)",
            "ftp://example.com/file.png",
            "data:image/png;base64,AAA",
            "https://example.com/has space.png",
            "not-a-url",
        ):
            with self.assertRaises(ValueError):
                validate_http_url(bad_url)
            self.assertTrue(validate_embed_draft(EmbedDraft(title="Hi", image_url=bad_url)))

        # Colors
        self.assertEqual(parse_color_value("#5865F2"), 0x5865F2)
        self.assertEqual(parse_color_value("f0a"), 0xFF00AA)
        self.assertEqual(parse_color_value("rgb(88, 101, 242)"), 0x5865F2)
        self.assertEqual(parse_color_value(0x57F287), 0x57F287)
        with self.assertRaises(ValueError):
            parse_color_value("not-a-color")
        with self.assertRaises(ValueError):
            parse_color_value(0x1FFFFFF)

        # Message link parser
        self.assertEqual(
            parse_message_link("https://discord.com/channels/111/222/333"),
            (111, 222, 333),
        )
        self.assertEqual(
            parse_message_link("https://canary.discordapp.com/channels/11/22/33/"),
            (11, 22, 33),
        )
        self.assertIsNone(parse_message_link("https://example.com/channels/1/2/3"))

    def test_variable_substitution_and_unknown_vars_literal(self):
        user = _FakeMember(99, display_name="Kaity")
        guild = SimpleNamespace(id=1, name="Aiko Lounge", member_count=128)
        channel = SimpleNamespace(id=55, mention="<#55>")
        fixed_now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)

        text = (
            "Hi {user} ({username})! Welcome to {server} (#{membercount}) in {channel} on {date}. "
            "Keep {unknown} and {role_1} and {unclosed literal."
        )
        result = substitute_variables(text, user=user, guild=guild, channel=channel, now=fixed_now)
        self.assertEqual(
            result,
            "Hi <@99> (Kaity)! Welcome to Aiko Lounge (#128) in <#55> on Dec 30, 2026. "
            "Keep {unknown} and {role_1} and {unclosed literal.",
        )

        draft = EmbedDraft(
            content="Welcome {user}!",
            title="{server} · {date}",
            description="Member #{membercount} in {channel} — {mystery}",
            author_name="{username}",
            footer_text="{server} · {unknown}",
            image_url="https://example.com/img?tag={server}",
            fields=[EmbedField("{username}'s Info", "In {channel} ({other})", True)],
        )
        applied = apply_variables_to_draft(draft, user=user, guild=guild, channel=channel, now=fixed_now)
        self.assertEqual(applied.content, "Welcome <@99>!")
        self.assertEqual(applied.title, "Aiko Lounge · Dec 30, 2026")
        self.assertIn("Member #128 in <#55> — {mystery}", applied.description)
        self.assertEqual(applied.author_name, "Kaity")
        self.assertEqual(applied.footer_text, "Aiko Lounge · {unknown}")
        self.assertEqual(applied.fields[0].name, "Kaity's Info")
        self.assertEqual(applied.fields[0].value, "In <#55> ({other})")
        # URLs are never mutated by variable substitution
        self.assertEqual(applied.image_url, "https://example.com/img?tag={server}")

    def test_render_classic_embed_and_cv2_within_limits(self):
        async def _run():
            fields = [
                EmbedField(f"Field {i}", f"Value number {i} with details", inline=(i % 2 == 0))
                for i in range(MAX_FIELDS)
            ]
            draft = EmbedDraft(
                content="Announcement for {server}!",
                title="Full Stress Test Panel",
                description="Main body for {user} on {date}.",
                color=0x38BDF8,
                author_name="{username}",
                author_icon_url="https://example.com/a.png",
                footer_text="{server} footer",
                footer_icon_url="https://example.com/f.png",
                thumbnail_url="https://example.com/thumb.png",
                image_url="https://example.com/banner.png",
                timestamp=True,
                fields=fields,
                render_mode="classic",
            )
            user = _FakeMember(7, display_name="Owner")
            guild = SimpleNamespace(id=1, name="TestGuild", member_count=50, get_channel=lambda _cid: None)
            channel = SimpleNamespace(id=10, mention="<#10>")
            now = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)

            # Classic render
            content, embed = build_classic_payload(draft, user=user, guild=guild, channel=channel, now=now)
            self.assertEqual(content, "Announcement for TestGuild!")
            self.assertIsInstance(embed, discord.Embed)
            self.assertEqual(len(embed.fields), MAX_FIELDS)
            self.assertEqual(embed.author.name, "Owner")
            self.assertEqual(embed.footer.text, "TestGuild footer")
            self.assertEqual(embed.thumbnail.url, "https://example.com/thumb.png")
            self.assertEqual(embed.image.url, "https://example.com/banner.png")
            self.assertIsNotNone(embed.timestamp)

            # CV2 standalone render (with 25 fields + thumbnail + image + content + footer + timestamp)
            cv2_view = build_cv2_view(draft, user=user, guild=guild, channel=channel, now=now)
            cv2_payload = cv2_view.to_components()
            self.assertLessEqual(_count_nodes(cv2_payload), discord.ui.DesignerView.MAX_ITEMS)
            self.assertLessEqual(_total_cv2_text_chars(cv2_view), 4000)

            # Verify CV2 actually uses Section+Thumbnail, Separator, MediaGallery, TextDisplay
            comp_types = {c.get("type") for c in _walk_components(cv2_payload)}
            self.assertIn(int(discord.ComponentType.container), comp_types)
            self.assertIn(int(discord.ComponentType.section), comp_types)
            self.assertIn(int(discord.ComponentType.thumbnail), comp_types)
            self.assertIn(int(discord.ComponentType.separator), comp_types)
            self.assertIn(int(discord.ComponentType.media_gallery), comp_types)
            self.assertIn(int(discord.ComponentType.text_display), comp_types)

            # Oversized classic draft (near 6000 chars) still renders safely under 4000 CV2 chars
            huge = EmbedDraft(
                title="Big",
                description="D" * 3500,
                fields=[EmbedField("F1", "V" * 1000), EmbedField("F2", "W" * 1000)],
                footer_text="Bottom note",
                render_mode="cv2",
            )
            self.assertEqual(validate_embed_draft(huge), [])
            _, _, was_trimmed = build_cv2_container(huge, char_budget=3850)
            self.assertTrue(was_trimmed)
            huge_view = build_cv2_view(huge)
            self.assertLessEqual(_count_nodes(huge_view.to_components()), discord.ui.DesignerView.MAX_ITEMS)
            self.assertLessEqual(_total_cv2_text_chars(huge_view), 4000)

            # Both Studio views (Classic <= 5 rows; CV2 <= 40 nodes & <= 4000 chars) across all 3 tabs
            store = EmbedStore(self.conn)
            for i in range(5):
                store.save(1, f"Preset {i}", EmbedDraft(title=f"P{i}", description="Desc"))
                store.record_sent(1, 10, 8000 + i, EmbedDraft(title=f"Sent {i}", description="Body"))
            sessions = StudioSessionStore()
            bot = SimpleNamespace(_embed_store=store, _embed_sessions=sessions)

            for mode in ("classic", "cv2"):
                d_mode = draft.clone()
                d_mode.render_mode = mode
                sess = sessions.create(guild_id=1, owner_id=7, channel_id=10, draft=d_mode)
                for tab in ("main", "fields", "manage"):
                    sess.tab = tab
                    resp = build_studio_response(bot, sess, user=user, guild=guild, channel=channel)
                    view = resp["view"]
                    if mode == "classic":
                        self.assertIsInstance(view, ClassicEmbedStudioView)
                        self.assertLessEqual(len(view.to_components()), 5, f"Classic tab={tab} exceeded 5 rows")
                    else:
                        self.assertIsInstance(view, CV2EmbedStudioView)
                        nodes = _count_nodes(view.to_components())
                        chars = _total_cv2_text_chars(view)
                        self.assertLessEqual(nodes, discord.ui.DesignerView.MAX_ITEMS, f"CV2 tab={tab} exceeded 40 ({nodes})")
                        self.assertLessEqual(chars, 4000, f"CV2 tab={tab} exceeded 4000 chars ({chars})")

            # Guide & export views stay within 40 nodes
            guide = build_variables_guide_view()
            self.assertLessEqual(_count_nodes(guide.to_components()), discord.ui.DesignerView.MAX_ITEMS)
            exp_view, exp_file = build_export_payload(draft, name="Rules Panel")
            self.assertLessEqual(_count_nodes(exp_view.to_components()), discord.ui.DesignerView.MAX_ITEMS)
            self.assertTrue(exp_file.filename.endswith(".json"))

        asyncio.run(_run())

    def test_import_discohook_aiko_roundtrip_and_invalid_rejection(self):
        # 1. Discohook-style payload
        discohook = {
            "content": "Check out our new rules!",
            "embeds": [
                {
                    "title": "Welcome to Server",
                    "description": "Read below carefully.",
                    "color": 5814783,
                    "author": {
                        "name": "Admin Team",
                        "icon_url": "https://example.com/icon.png",
                    },
                    "footer": {
                        "text": "Updated today",
                        "icon_url": "https://example.com/foot.png",
                    },
                    "thumbnail": {"url": "https://example.com/thumb.png"},
                    "image": {"url": "https://example.com/img.png"},
                    "timestamp": "2026-12-30T00:00:00.000Z",
                    "fields": [
                        {"name": "Rule 1", "value": "Be respectful", "inline": True},
                        {"name": "Rule 2", "value": "No spam", "inline": False},
                    ],
                }
            ],
            "attachments": [],
        }
        draft, name = import_embed_json(json.dumps(discohook))
        self.assertIsNone(name)
        self.assertEqual(draft.content, "Check out our new rules!")
        self.assertEqual(draft.title, "Welcome to Server")
        self.assertEqual(draft.color, 5814783)
        self.assertEqual(draft.author_name, "Admin Team")
        self.assertEqual(draft.footer_text, "Updated today")
        self.assertEqual(draft.thumbnail_url, "https://example.com/thumb.png")
        self.assertEqual(draft.image_url, "https://example.com/img.png")
        self.assertTrue(draft.timestamp)
        self.assertEqual(len(draft.fields), 2)
        self.assertTrue(draft.fields[0].inline)

        # 2. Aiko export -> import round-trip (preserving render_mode, name, components)
        draft.render_mode = "cv2"
        draft.components = [{"type": "button", "label": "Next Round"}]
        exported_dict = export_embed_dict(draft, name="Rules Card")
        self.assertEqual(exported_dict["schema_version"], SCHEMA_VERSION)
        self.assertEqual(len(exported_dict["embeds"]), 1)

        reimported, re_name = import_embed_json(export_embed_json(draft, name="Rules Card"))
        self.assertEqual(re_name, "Rules Card")
        self.assertEqual(reimported.render_mode, "cv2")
        self.assertEqual(reimported.title, draft.title)
        self.assertEqual(reimported.fields, draft.fields)
        self.assertEqual(reimported.components, [{"type": "button", "label": "Next Round"}])

        # 3. Single flat embed object
        flat, _ = import_embed_json({"title": "Flat Embed", "description": "Works too", "color": "#57F287"})
        self.assertEqual(flat.title, "Flat Embed")
        self.assertEqual(flat.color, 0x57F287)

        # 4. Invalid payloads rejected cleanly
        bad_cases = [
            "{broken json",
            "[]",
            {"schema_version": 99, "embeds": [{"title": "x"}]},
            {"render_mode": "html", "embeds": [{"title": "x"}]},
            {"embeds": [{"title": "x" * 257}]},
            {"embeds": [{"description": "x" * 4097}]},
            {"embeds": [{"footer": {"text": "x" * 2049}}]},
            {"embeds": [{"title": "x", "fields": [{"name": "f", "value": "v"}] * 26}]},
            {"embeds": [{"title": "x", "fields": [{"name": "f", "value": "v", "inline": "yes"}]}]},
            {"embeds": [{"title": "x", "image": {"url": "javascript:alert(1)"}}]},
            {"embeds": [{"title": "x", "thumbnail": {"url": "ftp://bad.host/a.png"}}]},
            {"embeds": []},  # completely empty
            {"content": "", "embeds": [{}]},
            {"components": "not-a-list", "embeds": [{"title": "x"}]},
            b"{" + b" " * MAX_IMPORT_BYTES + b"}",
        ]
        for bad in bad_cases:
            with self.assertRaises(ValueError, msg=f"Should have rejected: {str(bad)[:80]}"):
                import_embed_json(bad)

    def test_all_starter_templates_valid_and_renderable(self):
        expected_keys = {"rules", "announcement", "verify", "self-roles", "ticket", "welcome"}
        self.assertEqual(set(STARTER_TEMPLATES.keys()), expected_keys)
        self.assertIsNotNone(get_starter_template("ticket-panel"))
        self.assertIsNotNone(get_starter_template("selfroles"))

        user = _FakeMember(12, display_name="Alex")
        guild = SimpleNamespace(id=1, name="Pixel Club", member_count=42)
        channel = SimpleNamespace(id=9, mention="<#9>")
        now = datetime(2026, 12, 30, 8, 0, tzinfo=UTC)

        async def _run():
            for key, tpl in STARTER_TEMPLATES.items():
                self.assertEqual(validate_embed_draft(tpl.draft), [], f"Template {key} invalid")
                content, embed = build_classic_payload(tpl.draft, user=user, guild=guild, channel=channel, now=now)
                self.assertTrue(content or embed, f"Template {key} rendered empty")
                cv2_view = build_cv2_view(tpl.draft, user=user, guild=guild, channel=channel, now=now)
                self.assertLessEqual(_count_nodes(cv2_view.to_components()), discord.ui.DesignerView.MAX_ITEMS)
                self.assertLessEqual(_total_cv2_text_chars(cv2_view), 4000)

            # Welcome template substitutes variables visibly
            w_content, w_embed = build_classic_payload(
                STARTER_TEMPLATES["welcome"].draft,
                user=user,
                guild=guild,
                channel=channel,
                now=now,
            )
            self.assertIn("<@12>", w_content)
            self.assertIn("Pixel Club", w_content)
            self.assertIn("#42", w_embed.description)
            self.assertIn("<#9>", w_embed.description)

        asyncio.run(_run())

    def test_session_bounds_undo_permissions_and_send_edit_flows(self):
        # Bounded LRU session store & TTL pruning
        sessions = StudioSessionStore(max_sessions=2, ttl_seconds=60)
        s1 = sessions.create(guild_id=1, owner_id=1, channel_id=10, now=100.0)
        s2 = sessions.create(guild_id=1, owner_id=2, channel_id=10, now=101.0)
        s3 = sessions.create(guild_id=1, owner_id=3, channel_id=10, now=102.0)
        self.assertEqual(len(sessions), 2)
        self.assertIsNone(sessions.get(s1.session_id, now=103.0))  # evicted
        self.assertIsNotNone(sessions.get(s2.session_id, now=103.0))
        self.assertIsNotNone(sessions.get(s3.session_id, now=103.0))
        self.assertEqual(sessions.prune(now=200.0), 2)
        self.assertEqual(len(sessions), 0)

        # Undo stack depth & restoration
        sess = sessions.create(guild_id=1, owner_id=1, channel_id=10)
        for i in range(MAX_UNDO_DEPTH + 5):
            sess.push_undo()
            sess.draft.title = f"Step {i}"
        self.assertEqual(len(sess.undo_stack), MAX_UNDO_DEPTH)
        self.assertTrue(sess.undo())
        self.assertEqual(sess.draft.title, f"Step {MAX_UNDO_DEPTH + 3}")

        # Permissions, field reorder, mode switch, send, and edit-in-place
        async def _run():
            store = EmbedStore(self.conn)
            bot = SimpleNamespace(_embed_store=store, _embed_sessions=sessions, user=SimpleNamespace(id=500))
            draft = EmbedDraft(
                title="Original",
                description="Body",
                fields=[EmbedField("First", "1"), EmbedField("Second", "2")],
                render_mode="classic",
            )
            sess2 = sessions.create(guild_id=1, owner_id=42, channel_id=10, draft=draft)
            view = ClassicEmbedStudioView(bot, sess2)

            # Non-owner blocked
            inter_other = SimpleNamespace(
                guild_id=1,
                user=_FakeMember(99, manage_guild=True),
                response=SimpleNamespace(send_message=AsyncMock()),
            )
            self.assertFalse(await view.interaction_check(inter_other))

            # Missing manage_guild blocked
            inter_noperm = SimpleNamespace(
                guild_id=1,
                user=_FakeMember(42, manage_guild=False),
                response=SimpleNamespace(send_message=AsyncMock()),
            )
            self.assertFalse(await view.interaction_check(inter_noperm))

            # Owner with manage_guild allowed
            owner = _FakeMember(42, manage_guild=True)
            inter_ok = SimpleNamespace(
                guild_id=1,
                guild=SimpleNamespace(id=1, name="Guild", member_count=5, get_channel=lambda _cid: None),
                channel=SimpleNamespace(id=10, mention="<#10>"),
                user=owner,
                response=SimpleNamespace(
                    is_done=lambda: False,
                    edit_message=AsyncMock(),
                    send_message=AsyncMock(),
                ),
                followup=SimpleNamespace(send=AsyncMock()),
            )
            self.assertTrue(await view.interaction_check(inter_ok))

            # Move field down & undo
            sess2.selected_field_idx = 0
            await view._on_move_field_down(inter_ok)
            self.assertEqual([f.name for f in sess2.draft.fields], ["Second", "First"])
            await view._on_undo(inter_ok)
            self.assertEqual([f.name for f in sess2.draft.fields], ["First", "Second"])

            # Mode switch classic -> cv2 edits old ephemeral and follows up with CV2 view
            await view._on_toggle_mode(inter_ok)
            self.assertEqual(sess2.draft.render_mode, "cv2")
            inter_ok.followup.send.assert_awaited_once()
            followup_view = inter_ok.followup.send.call_args.kwargs["view"]
            self.assertIsInstance(followup_view, CV2EmbedStudioView)

            # send_embed_to_channel & edit_existing_message (classic + cv2)
            sent_classic = SimpleNamespace(id=701, jump_url="https://discord.com/channels/1/10/701", edit=AsyncMock())
            ch = SimpleNamespace(id=10, mention="<#10>", send=AsyncMock(return_value=sent_classic))

            d_classic = EmbedDraft(content="Hi", title="Hello", description="World", render_mode="classic")
            await send_embed_to_channel(ch, d_classic, user=owner)
            self.assertIn("embed", ch.send.call_args.kwargs)
            self.assertEqual(ch.send.call_args.kwargs["content"], "Hi")

            await edit_existing_message(sent_classic, d_classic, user=owner, channel=ch)
            self.assertEqual(len(sent_classic.edit.call_args.kwargs["embeds"]), 1)

            d_cv2 = EmbedDraft(title="Hello CV2", description="World", render_mode="cv2")
            await send_embed_to_channel(ch, d_cv2, user=owner)
            self.assertIsInstance(ch.send.call_args.kwargs["view"], discord.ui.DesignerView)

            sent_cv2 = SimpleNamespace(id=702, edit=AsyncMock(), channel=ch)
            await edit_existing_message(sent_cv2, d_cv2, user=owner)
            self.assertIsInstance(sent_cv2.edit.call_args.kwargs["view"], discord.ui.DesignerView)

            # Fallback reconstruction from Discord message
            fake_emb = discord.Embed(title="Recovered", description="From Discord", color=0x5865F2)
            fake_emb.add_field(name="A", value="B", inline=True)
            fake_msg = SimpleNamespace(content="Top", embeds=[fake_emb], components=[], flags=SimpleNamespace(is_components_v2=False))
            rec_draft = draft_from_discord_message(fake_msg)
            self.assertEqual(rec_draft.content, "Top")
            self.assertEqual(rec_draft.title, "Recovered")
            self.assertEqual(len(rec_draft.fields), 1)

        asyncio.run(_run())

    def test_classic_studio_near_max_draft_stays_under_combined_embed_limit(self):
        async def _run():
            # Regression: near-max classic draft + studio status embed broke
            # Discord's 6,000-char combined limit and 400'd on open.
            def embed_chars(embed):
                total = len(embed.title or "") + len(embed.description or "")
                total += len(embed.author.name or "") if embed.author else 0
                total += len(embed.footer.text or "") if embed.footer else 0
                return total + sum(len(f.name or "") + len(f.value or "") for f in embed.fields)

            store = EmbedStore(self.conn)
            sessions = StudioSessionStore()
            bot = SimpleNamespace(_embed_store=store, _embed_sessions=sessions)
            user = SimpleNamespace(id=7, mention="<@7>", display_name="Kaity", name="kaity")
            guild = SimpleNamespace(id=1, name="Guild", member_count=42)
            channel = SimpleNamespace(id=10, mention="<#10>", name="general")

            for desc_len in (3500, 3900, 3950):
                draft = EmbedDraft(
                    title="Big",
                    description="D" * desc_len,
                    fields=[EmbedField("F1", "V" * 1000), EmbedField("F2", "W" * 1000)],
                    footer_text="Bottom note",
                    render_mode="classic",
                )
                self.assertEqual(validate_embed_draft(draft), [])
                sess = sessions.create(guild_id=1, owner_id=7, channel_id=10, draft=draft)
                sess.status_note = "Loaded a very large saved embed."
                resp = build_studio_response(bot, sess, user=user, guild=guild, channel=channel)
                total = sum(embed_chars(e) for e in resp["embeds"])
                self.assertLessEqual(total, MAX_TOTAL_EMBED_CHARS, f"desc={desc_len} total={total}")
                # Preview itself is never trimmed; only the status display gives way.
                self.assertEqual(resp["embeds"][0].description, "D" * desc_len)
                self.assertLessEqual(len(resp["view"].to_components()), 5)

        asyncio.run(_run())

    def test_embed_cog_loads_with_explicit_subcommands_and_no_map_to(self):
        async def _run():
            bot = Aiko()
            try:
                loaded, failed = bot.loader.load_all()
                self.assertEqual(failed, 0)
                cog = bot.get_cog("EmbedBuilder")
                self.assertIsNotNone(cog)
                sub_names = {s.name for s in cog.embed.slash_variant.subcommands}
                for expected in ("create", "send", "edit", "list", "rename", "duplicate", "delete", "export", "import"):
                    self.assertIn(expected, sub_names)
                self.assertIsNone(cog.embed.mapped)
            finally:
                for c in list(bot.cogs.values()):
                    c.cog_unload()
                bot.db.close()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
