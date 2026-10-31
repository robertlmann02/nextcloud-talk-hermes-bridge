"""Fresh-topic guards using synthetic rooms and a disposable memory database."""
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

from nextcloud_talk_hermes_bridge import talk_context as context


class FreshTopicTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {
            "TALK_CONTEXT_DIR": tmp.name,
            "TALK_MEMORY_DB_PATH": os.path.join(tmp.name, "memory.sqlite3"),
            "TALK_LOCAL_MEMORY_CONTEXT": "1",
            "TALK_MEMORY_RETRIEVAL_SCOPE": "room",
        })
        env.start()
        self.addCleanup(env.stop)

    def seed_room(self):
        context.append_turn("alpha", "user", "User", "Draft a detailed picnic invitation", 1)
        context.append_turn("alpha", "assistant", "Assistant", "STALE_INVITATION_REPLY", 2)

    def packet(self, message, **kwargs):
        return context.build_context_packet("alpha", "test-app", "Test Assistant", current_message=message, namespace="test", **kwargs)

    def test_greetings_and_operational_requests_drop_stale_room_state(self):
        self.seed_room()
        for message in ("Hello!", "Good morning", "Let’s try again, hello!",
                        "Check atlas", "Can you reach atlas?", "Restart the database service",
                        "Is the website online?", "Write a recipe for tomato soup"):
            with self.subTest(message=message):
                packet = self.packet(message)
                self.assertNotIn("STALE_INVITATION_REPLY", packet)
                self.assertNotIn("picnic invitation", packet)
                self.assertIn(message, packet)
                self.assertIn("omitted for a fresh topic or greeting", packet)

    def test_followups_keep_context_with_word_boundaries(self):
        self.seed_room()
        for message in ("Make it shorter", "Continue", "yes", "Check that service again",
                        "Can you restart it?", "Use the previous version and make the final paragraph much shorter",
                        "What did we have on the GitHub page before for new Linux users?"):
            with self.subTest(message=message):
                self.assertTrue(context._looks_like_followup(message))
                self.assertIn("STALE_INVITATION_REPLY", self.packet(message))
        for message in ("Check the website availability", "Write a tutorial about satellite communication"):
            with self.subTest(message=message):
                self.assertFalse(context._looks_like_followup(message))

    def test_boundary_clears_working_state_without_deleting_history(self):
        self.seed_room()
        for message in ("Hello!", "Check atlas"):
            with self.subTest(message=message):
                context.append_turn("alpha", "user", "User", message, 3)
                history_path, working_path = context._paths("alpha")
                state = json.loads(working_path.read_text())
                self.assertNotIn("last_assistant_reply", state)
                self.assertNotIn("picnic invitation", str(state))
                self.assertIn("STALE_INVITATION_REPLY", history_path.read_text())
                self.assertNotIn("STALE_INVITATION_REPLY", self.packet("Continue"))

    def test_resume_omission_does_not_restore_stale_working_state(self):
        self.seed_room()
        packet = self.packet("Check atlas", include_history=False)
        self.assertNotIn("STALE_INVITATION_REPLY", packet)
        self.assertIn("Hermes resume/session history already replays this room", packet)

    def test_empty_message_preserves_legacy_context(self):
        self.seed_room()
        self.assertIn("STALE_INVITATION_REPLY", self.packet(""))

    def test_header_and_packet_budget_survive_large_memory(self):
        for budget in (1300, 1500, 9000):
            with self.subTest(budget=budget), mock.patch.object(context, "MAX_PACKET_CHARS", budget), mock.patch.object(context, "build_local_memory_context", return_value="MEMORY " * 10000):
                packet = self.packet("Hello")
                self.assertLessEqual(len(packet), budget)
                self.assertTrue(packet.startswith("NEXTCLOUD TALK CONTEXT PACKET"))
                self.assertIn("Do not mix identities across assistants, profiles, or users.", packet)
                self.assertIn("Current user message (highest priority): Hello", packet)

    def test_tiny_memory_remainder_never_exceeds_packet_budget(self):
        with mock.patch.object(context, "build_local_memory_context", return_value=""):
            base = self.packet("Hello")
        for remaining in (1, 10, 34, 35):
            budget = len(base) + len("\n\nLOCAL MEMORY CONTEXT:\n") + remaining
            with self.subTest(remaining=remaining), mock.patch.object(context, "MAX_PACKET_CHARS", budget), mock.patch.object(context, "build_local_memory_context", return_value="memory" * 1000):
                self.assertLessEqual(len(self.packet("Hello")), budget)

    def test_new_task_followup_keeps_only_new_working_history(self):
        self.seed_room()
        context.append_turn("alpha", "user", "User", "Check atlas", 3)
        context.append_turn("alpha", "assistant", "Assistant", "ATLAS_REPLY", 4)
        packet = self.packet("Make it shorter")
        self.assertIn("ATLAS_REPLY", packet)
        self.assertNotIn("STALE_INVITATION_REPLY", packet)

    def test_short_identifier_recall_uses_real_fts(self):
        self.index("alpha", "IP address for atlas", message_id=1)
        packet = context.build_local_memory_context("IP", "alpha", "test")
        self.assertIn("IP address for atlas", packet)

    def test_fts_deduplicates_meaningful_terms_and_preserves_short_identifiers(self):
        self.assertEqual(context._fts_query("Can you please check atlas atlas?"), "atlas*")
        self.assertEqual(context._fts_query("the atlas database"), "atlas* AND database*")
        self.assertEqual(context._fts_query("IP"), "ip*")
        self.assertEqual(context._fts_query("please can you"), '""')

    def test_fts_query_is_safe_for_punctuation_and_operators(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE VIRTUAL TABLE sample USING fts5(content)")
        conn.execute("INSERT INTO sample VALUES ('atlas database ip')")
        for query in ('atlas OR database', 'atlas:database', '"atlas"', 'atlas* --', 'IP'):
            with self.subTest(query=query):
                conn.execute("SELECT * FROM sample WHERE sample MATCH ?", (context._fts_query(query),)).fetchall()

    def index(self, room, content, namespace="test", message_id=1):
        context.sync_local_memory_message(room, "user", "User", content, namespace, message_id)

    def test_search_requires_meaningful_cooccurrence_not_common_words(self):
        self.index("alpha", "Can you please draft an invitation", message_id=1)
        self.index("alpha", "atlas runs the database", message_id=2)
        self.index("alpha", "atlas hosts a wiki", message_id=3)
        packet = context.build_local_memory_context("Can you check atlas database?", "alpha", "test")
        self.assertIn("atlas runs the database", packet)
        self.assertNotIn("draft an invitation", packet)
        self.assertNotIn("hosts a wiki", packet)

    def test_no_match_fresh_question_does_not_fall_back_to_latest_messages(self):
        self.index("alpha", "STALE_INVITATION_REPLY")
        for query in ("Check atlas", "Hello!", "Can you please"):
            with self.subTest(query=query):
                self.assertNotIn("STALE_INVITATION_REPLY", context.build_local_memory_context(query, "alpha", "test"))
        self.assertNotIn("STALE_INVITATION_REPLY", context.build_local_memory_context("Continue that", "alpha", "test"))

    def test_greeting_does_not_retrieve_old_greeting_messages(self):
        self.index("alpha", "Hello STALE_GREETING")
        self.assertNotIn("STALE_GREETING", context.build_local_memory_context("Hello", "alpha", "test"))

    def test_room_namespace_and_workspace_scope_are_preserved(self):
        self.index("alpha", "atlas ALPHA", message_id=1)
        self.index("beta", "atlas BETA", message_id=2)
        self.index("alpha", "atlas OTHER_NAMESPACE", namespace="other", message_id=3)
        packet = context.build_local_memory_context("atlas", "alpha", "test")
        self.assertIn("ALPHA", packet)
        self.assertNotIn("BETA", packet)
        self.assertNotIn("OTHER_NAMESPACE", packet)
        with mock.patch.dict(os.environ, {"TALK_MEMORY_RETRIEVAL_SCOPE": "workspace"}):
            packet = context.build_local_memory_context("atlas", "alpha", "test")
        self.assertIn("BETA", packet)
        self.assertNotIn("OTHER_NAMESPACE", packet)

    def test_durable_memories_representations_and_global_conclusions_survive(self):
        conn = context._db_connect()
        assert conn is not None
        self.addCleanup(conn.close)
        context._init_memory_tables(conn)
        ts = context._now_iso()
        for namespace in ("test", "other"):
            conn.execute("INSERT INTO memories(id, namespace, content, created_at, updated_at) VALUES (?, ?, ?, ?, ?)", (namespace, namespace, "atlas DURABLE_" + namespace, ts, ts))
            conn.execute("INSERT INTO memories_fts(id, namespace, content) VALUES (?, ?, ?)", (namespace, namespace, "atlas DURABLE_" + namespace))
            conn.execute("INSERT INTO representations(id, namespace, content, created_at, updated_at) VALUES (?, ?, ?, ?, ?)", (namespace, namespace, "CARD_" + namespace, ts, ts))
        for label, room in (("GLOBAL", None), ("ROOM", "talk_alpha"), ("OTHER_ROOM", "talk_beta")):
            conn.execute("INSERT INTO conclusions(id, namespace, session_id, content, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)", (label, "test", room, "atlas CONCLUSION_" + label, ts, ts))
            conn.execute("INSERT INTO conclusions_fts(id, namespace, session_id, content) VALUES (?, ?, ?, ?)", (label, "test", room, "atlas CONCLUSION_" + label))
        conn.commit()
        packet = context.build_local_memory_context("atlas", "alpha", "test")
        for value in ("DURABLE_test", "CARD_test", "CONCLUSION_GLOBAL", "CONCLUSION_ROOM"):
            self.assertIn(value, packet)
        for value in ("DURABLE_other", "CARD_other", "CONCLUSION_OTHER_ROOM"):
            self.assertNotIn(value, packet)


if __name__ == "__main__":
    unittest.main()
