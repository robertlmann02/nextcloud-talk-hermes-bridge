"""Offline scratch-only regression tests for bridge context, not providers."""
from contextlib import closing
import concurrent.futures
import importlib
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from nextcloud_talk_hermes_bridge import talk_context as c
from nextcloud_talk_hermes_bridge import context_store as store


def writer(root, number):
    os.environ['TALK_CONTEXT_DIR'] = root
    c.append_turn('room', 'user', 'Actor', f'marker {number}', number)


class ContextV2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {
            'TALK_CONTEXT_DIR': str(self.root / 'context'),
            'TALK_MEMORY_DB_PATH': str(self.root / 'memory.db'),
            'TALK_LOCAL_MEMORY_CONTEXT': '1',
            'TALK_MEMORY_RETRIEVAL_SCOPE': 'room',
            'TALK_CONTEXT_RETENTION_TURNS': '0',
            'TALK_CONTEXT_MAX_TOKENS': '9000',
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def counts(self):
        with closing(sqlite3.connect(self.root / 'memory.db')) as db:
            return tuple(db.execute('select count(*) from ' + t).fetchone()[0]
                         for t in ('messages', 'messages_fts', 'memory_sessions'))

    def test_repeated_multiple_namespace_order_and_ids(self):
        for ns in ['two', 'one', 'two', 'one']:
            c.sync_local_memory_message('a/b', 'user', 'Actor', ns + ' marker', ns, 42)
        self.assertEqual(self.counts(), (2, 2, 2))
        for ns in ['one', 'two']:
            text = c.build_local_memory_context('marker', 'a/b', ns)
            self.assertIn(ns + ' marker', text)
            self.assertNotIn(('two' if ns == 'one' else 'one') + ' marker', text)
        with closing(sqlite3.connect(self.root / 'memory.db')) as db:
            ids = [r[0] for r in db.execute('select id from messages')]
        self.assertEqual(len(set(ids)), 2)
        self.assertTrue(all(i.startswith('msg_talk_v2_') for i in ids))

    def test_exact_keys_and_namespace_case(self):
        tokens = ['a/b', 'a?b', 'A', 'a', 'x' * 100 + 'a', 'x' * 100 + 'b']
        self.assertEqual(len({c._safe_token(t) for t in tokens}), len(tokens))
        for t in tokens:
            c.sync_local_memory_message(t, 'user', 'Actor', 'marker ' + t, 'Ns', 1)
        c.sync_local_memory_message(tokens[0], 'user', 'Actor', 'marker lower', 'ns', 1)
        self.assertEqual(self.counts(), (7, 7, 7))

    def test_concurrent_sqlite_and_fts(self):
        # Initialize once; exercise concurrent repeated sync on separate connections.
        c.sync_local_memory_message('room', 'user', 'Actor', 'marker', 'unit', 1)
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda n: c.sync_local_memory_message('room', 'user', 'Actor', 'marker', 'unit', n % 5 + 1), range(60)))
        self.assertEqual(self.counts(), (5, 5, 1))
        with closing(sqlite3.connect(self.root / 'memory.db')) as db:
            self.assertEqual(db.execute('pragma journal_mode').fetchone()[0], 'wal')

    def test_process_history_no_loss_or_default_retention(self):
        root = str(self.root / 'context')
        with concurrent.futures.ProcessPoolExecutor(max_workers=4) as pool:
            list(pool.map(writer, [root] * 90, range(90)))
        history, working = c._paths('room')
        rows = [json.loads(line) for line in history.read_text().splitlines()]
        self.assertEqual(len(rows), 90)
        self.assertEqual(len({r['message_id'] for r in rows}), 90)
        self.assertEqual(json.loads(working.read_text())['schemaVersion'], 2)

    def test_legacy_preserved_and_native_schema_untouched(self):
        legacy, state = c._legacy_paths('room')
        legacy.parent.mkdir(parents=True)
        original = json.dumps({'role': 'user', 'message': 'legacy marker', 'ts': 1}) + '\nmalformed historical evidence\n'
        legacy.write_text(original)
        state.write_text(json.dumps({'last_user_message': 'legacy marker'}))
        self.assertIn('legacy marker', c.build_context_packet('room', 'app', 'Assistant', current_message='continue that'))
        c.append_turn('room', 'user', 'Actor', 'new marker', 2)
        self.assertEqual(legacy.read_text(), original)
        self.assertIn('legacy marker', c.build_context_packet('room', 'app', 'Assistant', current_message='continue that'))
        with closing(sqlite3.connect(self.root / 'memory.db')) as db:
            c._init_memory_tables(db)
            db.execute("INSERT INTO messages VALUES ('old', 'unit', 'talk_room', 'peer', 'user', 'legacy marker', '2020', '{}')")
            db.execute("INSERT INTO messages_fts VALUES ('old', 'unit', 'talk_room', 'peer', 'user', 'legacy marker')")
            db.commit()
            schema = list(db.execute("select name, sql from sqlite_master order by name"))
        c.sync_local_memory_message('room', 'user', 'Actor', 'new marker', 'unit', 3)
        self.assertIn('legacy marker', c.build_local_memory_context('marker', 'room', 'unit'))
        with closing(sqlite3.connect(self.root / 'memory.db')) as db:
            self.assertEqual(schema, list(db.execute("select name, sql from sqlite_master order by name")))
            self.assertEqual(db.execute("select content from messages where id='old'").fetchone()[0], 'legacy marker')

    def test_user_scope_all_retrieval_and_files(self):
        for user in ['alice', 'bob']:
            c.append_turn('room', 'user', 'Actor', user + ' marker', 1, namespace='unit', user_id=user)
            c.sync_local_memory_message('room', 'user', 'Actor', user + ' marker', 'unit', 1, user_id=user)
        for scope in ['room', 'workspace']:
            with patch.dict(os.environ, {'TALK_MEMORY_RETRIEVAL_SCOPE': scope}):
                packet = c.build_context_packet('room', 'app', 'Assistant', current_message='continue marker', namespace='unit', user_id='alice')
                self.assertIn('alice marker', packet)
                self.assertNotIn('bob marker', packet)
        # Namespace-wide facts/representations from the unscoped provider never leak.
        with closing(sqlite3.connect(self.root / 'memory.db')) as db:
            db.execute("INSERT INTO representations VALUES ('r','unit',NULL,'peer_context','unscoped secret',1,'2020','2020','{}')")
            db.commit()
        self.assertNotIn('unscoped secret', c.build_local_memory_context('marker', 'room', 'unit', user_id='alice'))

    def test_legacy_working_only_and_reset(self):
        legacy, state = c._legacy_paths('room')
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({'last_assistant_reply': 'old marker'}))
        packet = c.build_context_packet('room', 'app', 'Assistant', current_message='continue that')
        self.assertIn('old marker', packet)
        c.reset_context('room')
        self.assertTrue(state.exists())
        self.assertNotIn('old marker', c.build_context_packet('room', 'app', 'Assistant', current_message='continue that'))

    def test_native_legacy_duplicate_fts_preserved(self):
        with closing(sqlite3.connect(self.root / 'memory.db')) as db:
            c._init_memory_tables(db)
            db.execute("INSERT INTO messages VALUES ('legacy', 'one', 'talk_room', 'p', 'user', 'historical marker', '2020', '{}')")
            for ns in ['one', 'one', 'two']:
                db.execute("INSERT INTO messages_fts VALUES ('legacy', ?, 'talk_room', 'p', 'user', 'historical marker')", (ns,))
            db.commit()
        for ns in ['one', 'one', 'two']:
            c.sync_local_memory_message('room', 'user', 'Actor', 'new marker', ns, 42)
        self.assertEqual(self.counts(), (3, 5, 2))
        text = c.build_local_memory_context('historical', 'room', 'one')
        self.assertEqual(text.count('- historical marker'), 1)
        self.assertNotIn('historical marker', c.build_local_memory_context('historical', 'room', 'two'))

    def test_namespace_file_isolation(self):
        c.append_turn('room', 'user', 'Actor', 'default secret', 1)
        c.append_turn('room', 'user', 'Actor', 'alpha marker', 1, namespace='alpha')
        packet = c.build_context_packet('room', 'app', 'Assistant', current_message='continue that', namespace='beta', context_namespace='beta')
        self.assertNotIn('default secret', packet)
        self.assertNotIn('alpha marker', packet)

    def test_working_cache_failure_recovers_from_committed_history(self):
        c.append_turn('room', 'user', 'Actor', 'old', 1)
        with patch.object(c, '_update_working', side_effect=OSError('cache failure')):
            with self.assertRaises(OSError):
                c.append_turn('room', 'user', 'Actor', 'fresh evidence', 2)
        packet = c.build_context_packet('room', 'app', 'Assistant', current_message='continue that')
        self.assertIn('fresh evidence', packet)

    def test_atomic_failure_preserves_original(self):
        c.append_turn('room', 'user', 'Actor', 'old', 1)
        history, _ = c._paths('room')
        before = history.read_bytes()
        with patch.object(store.os, 'replace', side_effect=OSError('injected')):
            with self.assertRaises(OSError):
                c.append_turn('room', 'user', 'Actor', 'new', 2)
        self.assertEqual(history.read_bytes(), before)
        self.assertEqual(list(history.parent.glob('.context-*')), [])

    def test_empty_input_and_budget(self):
        c.append_turn('room', 'user', 'Actor', '', 1)
        c.sync_local_memory_message('room', 'user', 'Actor', '', 'unit', 1)
        self.assertFalse(c._paths('room')[0].exists())
        self.assertFalse((self.root / 'memory.db').exists())
        self.assertEqual(c.build_local_memory_context('', 'room', 'unit'), '')
        for budget in [0, 1, 300, 2000]:
            packet = c.build_context_packet('room', 'app', 'Assistant', current_message='😀' * 10000, max_tokens=budget)
            self.assertLessEqual(len(packet.encode()), budget)
            self.assertLessEqual(len(packet), c.MAX_PACKET_CHARS)

    def test_opt_in_short_term_retention_only(self):
        with patch.dict(os.environ, {'TALK_CONTEXT_RETENTION_TURNS': '2'}):
            for n in range(4):
                c.append_turn('room', 'user', 'Actor', str(n), n)
                c.sync_local_memory_message('room', 'user', 'Actor', str(n), 'unit', n + 1)
        self.assertEqual(len(c._paths('room')[0].read_text().splitlines()), 2)
        self.assertEqual(self.counts(), (4, 4, 1))


if __name__ == '__main__':
    unittest.main()