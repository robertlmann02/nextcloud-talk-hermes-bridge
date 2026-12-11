"""Offline durable queue tests. All fixtures inherit the runner's TMPDIR."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from nextcloud_talk_hermes_bridge.database import BridgeDatabase, DatabaseOwnershipError
from nextcloud_talk_hermes_bridge.job_queue import (
    QueueFull, SQLiteJobQueue, StateConflict, WorkerPool, create_worker_pool,
)
from nextcloud_talk_hermes_bridge.migrations import APPLICATION_ID, MIGRATIONS


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bridge-queue-v2-')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'jobs.sqlite3'
        self.queues = []
        self.addCleanup(self.close_queues)

    def close_queues(self):
        for queue in self.queues:
            queue.close()

    def queue(self, **kwargs):
        queue = SQLiteJobQueue(self.path, **kwargs)
        self.queues.append(queue)
        return queue

    def enqueue(self, queue, key='e1', room='r1', **kwargs):
        return queue.enqueue({'message': key}, key, room, 'actor1', **kwargs)

    def until(self, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail('condition did not become true before deadline')
            threading.Event().wait(0.01)

    def test_atomic_dedup_race_across_connections(self):
        queues = [self.queue() for _ in range(8)]
        barrier = threading.Barrier(len(queues))
        def enqueue(queue):
            barrier.wait()
            return self.enqueue(queue)
        with ThreadPoolExecutor(max_workers=8) as executor:
            receipts = list(executor.map(enqueue, queues))
        self.assertEqual(1, len({r['id'] for r in receipts}))
        self.assertEqual(1, sum(not r['duplicate'] for r in receipts))
        self.assertEqual({'queued': 1}, queues[0].status()['counts'])
        self.assertIsNotNone(queues[0].claim('worker'))
        self.assertIsNone(queues[1].claim('worker2'))

    def test_capacity_does_not_reserve_rejected_event(self):
        queue = self.queue(max_pending=1)
        one = self.enqueue(queue)
        with self.assertRaises(QueueFull):
            self.enqueue(queue, 'e2')
        self.assertTrue(self.enqueue(queue)['duplicate'])
        queue.cancel(one['id'])
        self.assertFalse(self.enqueue(queue, 'e2')['duplicate'])

    def test_room_order_and_global_execution_bound(self):
        one, two = self.queue(), self.queue()
        a = self.enqueue(one, 'a')
        b = self.enqueue(one, 'b')
        c = self.enqueue(one, 'c', 'r2')
        self.assertEqual(a['id'], one.claim('w1')['id'])
        self.assertEqual(c['id'], two.claim('w2')['id'])
        self.assertIsNone(one.claim('w3'))
        one.complete(a['id'], worker_id='w1')
        self.assertEqual(b['id'], two.claim('w3')['id'])

    def test_claim_race_only_one_winner_per_room(self):
        queues = [self.queue(max_running=8) for _ in range(8)]
        for i in range(8):
            self.enqueue(queues[0], str(i))
        barrier = threading.Barrier(8)
        def claim(pair):
            i, queue = pair
            barrier.wait()
            return queue.claim(str(i))
        with ThreadPoolExecutor(max_workers=8) as executor:
            claims = list(executor.map(claim, enumerate(queues)))
        self.assertEqual(1, sum(job is not None for job in claims))

    def test_cancel_running_keeps_room_and_global_slot_until_ack(self):
        queue = self.queue(max_running=1)
        first = self.enqueue(queue)
        second = self.enqueue(queue, 'e2')
        queue.claim('w')
        self.assertFalse(queue.cancel(first['id'], actor_id='other'))
        self.assertTrue(queue.cancel(first['id'], actor_id='actor1'))
        self.assertEqual('running', queue.get(first['id'])['state'])
        self.assertIsNone(queue.claim('w2'))
        queue.acknowledge_cancel(first['id'], worker_id='w')
        self.assertEqual(second['id'], queue.claim('w2')['id'])

    def test_cancel_queued_unblocks_following_room_job(self):
        queue = self.queue()
        first = self.enqueue(queue)
        second = self.enqueue(queue, 'e2')
        queue.cancel(first['id'])
        self.assertEqual(second['id'], queue.claim('w')['id'])
        self.assertFalse(queue.cancel(first['id']))
        self.assertFalse(queue.cancel('missing'))

    def test_owner_fencing(self):
        queue = self.queue()
        job = self.enqueue(queue)
        queue.claim('right')
        for action in (queue.complete, queue.fail, queue.acknowledge_cancel):
            with self.assertRaises(StateConflict):
                action(job['id'], worker_id='wrong')
        queue.complete(job['id'], {'ok': True}, worker_id='right')
        with self.assertRaises(StateConflict):
            queue.complete(job['id'])

    def test_queued_survives_close_and_reopen(self):
        queue = self.queue()
        job = self.enqueue(queue)
        queue.close()
        reopened = self.queue()
        self.assertTrue(self.enqueue(reopened)['duplicate'])
        self.assertEqual(job['id'], reopened.claim('w')['id'])

    def test_open_never_recovers_another_active_owner(self):
        queue = self.queue()
        job = self.enqueue(queue)
        queue.claim('active')
        another = self.queue()
        self.assertEqual('running', another.get(job['id'])['state'])
        self.assertEqual(0, another.recover_interrupted(['dead']))
        self.assertEqual('running', queue.get(job['id'])['state'])

    def test_recovery_never_retries_even_explicitly_idempotent_running(self):
        queue = self.queue()
        job = self.enqueue(queue, idempotent=True, max_attempts=5)
        queue.claim('dead')
        queued = self.enqueue(queue, 'queued')
        queue.reserve_delivery('post', {'text': 'hello'}, job_id=job['id'])
        self.assertEqual(1, queue.recover_interrupted(['dead']))
        recovered = queue.get(job['id'])
        self.assertEqual('interrupted', recovered['state'])
        self.assertTrue(recovered['needs_review'])
        self.assertEqual('ambiguous', queue.get_delivery('post')['state'])
        self.assertFalse(queue.reserve_delivery('post', {'text': 'hello'}, job_id=job['id'])['created'])
        self.assertIsNone(queue.claim('new'))
        queue.reconcile(job['id'], operator_id='operator', evidence='Verified native work settled and effects reviewed')
        self.assertEqual(queued['id'], queue.claim('new')['id'])
        self.assertEqual(0, queue.recover_interrupted([]))

    def test_safe_retry_backoff_preserves_room_order(self):
        now = [100.0]
        queue = self.queue(clock=lambda: now[0], retry_base_seconds=2, retry_max_seconds=3)
        first = self.enqueue(queue, idempotent=True, max_attempts=3)
        self.enqueue(queue, 'later')
        queue.claim('w')
        failed = queue.fail(first['id'], retryable=True)
        self.assertEqual('queued', failed['state'])
        self.assertEqual(102, failed['available_at'])
        self.assertIsNone(queue.claim('w'))
        now[0] = 102
        self.assertEqual(2, queue.claim('w')['attempts'])
        self.assertEqual(105, queue.fail(first['id'], retryable=True)['available_at'])
        now[0] = 105
        queue.claim('w')
        self.assertEqual('failed', queue.fail(first['id'], retryable=True)['state'])
        self.assertEqual('later', queue.claim('w')['payload']['message'])

    def test_nonidempotent_and_ambiguous_failures_never_retry(self):
        queue = self.queue()
        with self.assertRaises(ValueError):
            self.enqueue(queue, max_attempts=2)
        job = self.enqueue(queue)
        queue.claim('w')
        self.assertEqual('failed', queue.fail(job['id'], retryable=True)['state'])
        safe = self.enqueue(queue, 'safe', idempotent=True, max_attempts=3)
        queue.claim('w')
        result = queue.fail(safe['id'], retryable=True, ambiguous=True)
        self.assertEqual('failed', result['state'])
        self.assertTrue(result['needs_review'])

    def test_retry_obeys_pending_limit(self):
        queue = self.queue(max_pending=1)
        job = self.enqueue(queue, idempotent=True, max_attempts=3)
        queue.claim('w')
        self.enqueue(queue, 'another')
        self.assertEqual('failed', queue.fail(job['id'], retryable=True)['state'])
        self.assertEqual(1, queue.status()['counts']['queued'])

    def test_deliveries_durable_one_winner_and_no_resend(self):
        queues = [self.queue() for _ in range(4)]
        barrier = threading.Barrier(4)
        def reserve(queue):
            barrier.wait()
            return queue.reserve_delivery('same', {'body': 'hello'})
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(reserve, queues))
        self.assertEqual(1, sum(result['created'] for result in results))
        queues[0].mark_delivery_sent('same', 'remote42')
        self.assertFalse(queues[1].reserve_delivery('same', {'body': 'hello'})['created'])
        self.assertEqual('remote42', queues[1].get_delivery('same')['remote_id'])
        with self.assertRaises(StateConflict):
            queues[0].reserve_delivery('same', {'body': 'different'})
        with self.assertRaises(StateConflict):
            queues[0].mark_delivery_ambiguous('same')

    def test_pending_and_ambiguous_deliveries_survive_reopen(self):
        queue = self.queue()
        queue.reserve_delivery('upload', {'file_digest': 'abc'})
        queue.close()
        queue = self.queue()
        self.assertFalse(queue.reserve_delivery('upload', {'file_digest': 'abc'})['created'])
        queue.mark_delivery_ambiguous('upload')
        self.assertFalse(queue.reserve_delivery('upload', {'file_digest': 'abc'})['created'])
        with self.assertRaises(StateConflict):
            queue.mark_delivery_sent('upload')

    def test_foreign_key_rejects_missing_job(self):
        queue = self.queue()
        with self.assertRaises(sqlite3.IntegrityError):
            queue.reserve_delivery('bad', {}, job_id='missing')
        self.assertIsNone(queue.get_delivery('bad'))
        with queue.db.transaction() as conn:
            self.assertEqual(1, conn.execute('PRAGMA foreign_keys').fetchone()[0])
            self.assertEqual([], conn.execute('PRAGMA foreign_key_check').fetchall())
            self.assertEqual('wal', conn.execute('PRAGMA journal_mode').fetchone()[0])
            self.assertEqual(5000, conn.execute('PRAGMA busy_timeout').fetchone()[0])

    def test_payload_and_receipt_retention_are_independent(self):
        now = [0.0]
        queue = self.queue(clock=lambda: now[0], payload_retention_seconds=5, receipt_retention_seconds=10)
        job = self.enqueue(queue)
        queue.claim('w')
        queue.reserve_delivery('forever', {}, job_id=job['id'])
        queue.complete(job['id'], {'private': 'output'})
        now[0] = 6
        self.assertEqual({'payloads': 1, 'receipts': 0}, queue.prune())
        self.assertIsNone(queue.get(job['id'])['payload'])
        self.assertTrue(self.enqueue(queue)['duplicate'])
        now[0] = 11
        self.assertEqual(1, queue.prune()['receipts'])
        self.assertIsNone(queue.get(job['id']))
        self.assertIsNone(queue.get_delivery('forever')['job_id'])
        self.assertFalse(queue.reserve_delivery('forever', {})['created'])

    def test_default_retention_preserves_receipts_and_payload(self):
        queue = self.queue()
        job = self.enqueue(queue)
        queue.claim('w')
        queue.complete(job['id'])
        self.assertEqual({'payloads': 0, 'receipts': 0}, queue.prune())
        self.assertIsNotNone(queue.get(job['id'])['payload'])

    def test_validation_and_limits(self):
        queue = self.queue(max_payload_bytes=32)
        for payload in ({'x': 'a' * 100}, {'x': float('nan')}):
            with self.assertRaises(ValueError):
                queue.enqueue(payload, 'key', 'room', 'actor')
        for key in ('', 'x' * 4097):
            with self.assertRaises(ValueError):
                queue.enqueue({}, key, 'room', 'actor')
        with self.assertRaises(ValueError):
            queue.list(limit=1001)
        self.assertEqual({}, queue.status()['counts'])

    def test_persisted_bounds_prevent_cross_connection_bypass(self):
        self.queue(max_running=1)
        with self.assertRaises(ValueError):
            self.queue(max_running=2)

    def test_identity_collision_is_rejected(self):
        queue = self.queue()
        self.enqueue(queue)
        with self.assertRaises(StateConflict):
            queue.enqueue({}, 'e1', 'other-room', 'actor1')
        with self.assertRaises(StateConflict):
            queue.enqueue({}, 'e1', 'r1', 'other-actor')

    def test_real_process_crash_recovery_and_atomic_acceptance(self):
        code = '''
import os,sys
from nextcloud_talk_hermes_bridge.job_queue import SQLiteJobQueue
q=SQLiteJobQueue(sys.argv[1])
j=q.enqueue({'message':'crashed'},'crash','room','actor',idempotent=True,max_attempts=5)
q.claim('crashed-owner')
q.reserve_delivery('crashed-post',{'text':'reply'},job_id=j['id'])
q.enqueue({'message':'queued'},'queued','room','actor')
os._exit(23)
'''
        result = subprocess.run([sys.executable, '-c', code, str(self.path)], capture_output=True, timeout=10)
        self.assertEqual(23, result.returncode, result.stderr.decode())
        queue = self.queue()
        self.assertEqual({'queued': 1, 'running': 1}, queue.status()['counts'])
        self.assertEqual(1, queue.recover_interrupted())
        self.assertIsNone(queue.claim('new-owner'))
        interrupted = queue.list(state='interrupted')[0]
        queue.reconcile(interrupted['id'], operator_id='operator', evidence='Verified crashed native owner settled')
        self.assertEqual('queued', queue.claim('new-owner')['payload']['message'])
        self.assertEqual('ambiguous', queue.get_delivery('crashed-post')['state'])

    def test_multiple_processes_obey_global_bound(self):
        queue = self.queue(max_running=2)
        for i in range(8):
            self.enqueue(queue, str(i), str(i))
        code = '''
import json,sys
from nextcloud_talk_hermes_bridge.job_queue import SQLiteJobQueue
q=SQLiteJobQueue(sys.argv[1],max_running=2)
j=q.claim(sys.argv[2])
print(json.dumps(j['id'] if j else None))
q.close()
'''
        children = [subprocess.Popen([sys.executable, '-c', code, str(self.path), f'p{i}'],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(6)]
        results = []
        for child in children:
            out, err = child.communicate(timeout=10)
            self.assertEqual(0, child.returncode, err.decode())
            results.append(json.loads(out))
        self.assertEqual(2, sum(value is not None for value in results))
        self.assertEqual(2, len({value for value in results if value is not None}))
        self.assertEqual(2, queue.status()['counts']['running'])

    def test_pool_fixed_workers_room_order_and_no_leaks(self):
        queue = self.queue(max_running=3)
        seen, active, peaks = [], set(), []
        lock = threading.Lock()
        def handler(job, token):
            with lock:
                self.assertNotIn(job['room_id'], active)
                active.add(job['room_id'])
                peaks.append(len(active))
                seen.append(job['payload']['message'])
            token.wait(0.015)
            with lock:
                active.remove(job['room_id'])
            return {'ok': True}
        for i in range(12):
            self.enqueue(queue, str(i), str(i % 3))
        pool = create_worker_pool(queue, handler, workers=3, poll_interval=0.01)
        self.addCleanup(pool.close)
        self.until(lambda: queue.status()['counts'].get('succeeded') == 12)
        self.assertTrue(pool.close())
        self.assertFalse(any(thread.is_alive() for thread in pool._threads))
        self.assertLessEqual(max(peaks), 3)
        self.assertGreaterEqual(max(peaks), 2)
        for room in range(3):
            self.assertEqual([str(i) for i in range(room, 12, 3)],
                             [key for key in seen if int(key) % 3 == room])
        self.assertEqual([], pool.errors)

    def test_pool_remote_cancel_token_and_shutdown(self):
        queue, remote = self.queue(), self.queue()
        job = self.enqueue(queue)
        started = threading.Event()
        def handler(job, token):
            started.set()
            token.wait(3)
        pool = WorkerPool(queue, handler).start()
        self.addCleanup(pool.close)
        self.assertTrue(started.wait(2))
        remote.cancel(job['id'])
        self.until(lambda: queue.get(job['id'])['state'] == 'cancelled')
        self.assertTrue(pool.close())

    def test_pool_shutdown_marks_partial_handler_interrupted(self):
        queue = self.queue()
        job = self.enqueue(queue)
        started = threading.Event()
        def handler(job, token):
            started.set()
            token.wait(4)
        pool = WorkerPool(queue, handler).start()
        self.addCleanup(pool.close)
        self.assertTrue(started.wait(2))
        self.assertTrue(pool.close())
        self.assertEqual('interrupted', queue.get(job['id'])['state'])
        self.assertTrue(queue.get(job['id'])['needs_review'])

    def test_pool_noncooperative_handler_reports_timeout_not_false_success(self):
        queue = self.queue()
        self.enqueue(queue)
        started, release = threading.Event(), threading.Event()
        def handler(job, token):
            started.set()
            release.wait(4)
        pool = WorkerPool(queue, handler, workers=1).start()
        self.addCleanup(pool.close)
        self.addCleanup(release.set)
        self.assertTrue(started.wait(2))
        before = time.monotonic()
        self.assertFalse(pool.close(timeout=0.02))
        self.assertLess(time.monotonic() - before, 0.5)
        self.assertEqual(1, queue.status()['counts']['running'])
        release.set()
        self.assertTrue(pool.join())
        self.assertEqual(1, queue.status()['counts']['interrupted'])

    def test_pool_exception_never_retries(self):
        queue = self.queue()
        job = self.enqueue(queue, idempotent=True, max_attempts=3)
        def handler(job, token):
            raise RuntimeError('sensitive error is not persisted')
        pool = WorkerPool(queue, handler).start()
        self.addCleanup(pool.close)
        self.until(lambda: queue.get(job['id'])['state'] == 'failed')
        self.assertTrue(pool.close())
        self.assertEqual(1, queue.get(job['id'])['attempts'])
        self.assertEqual('handler_exception', queue.get(job['id'])['error'])
        self.assertTrue(queue.get(job['id'])['needs_review'])

    def test_schema_rejects_foreign_database_without_changes(self):
        conn = sqlite3.connect(self.path)
        conn.execute('CREATE TABLE memories (private TEXT)')
        conn.execute("INSERT INTO memories VALUES ('do not alter')")
        conn.commit()
        conn.close()
        before = self.path.read_bytes()
        with self.assertRaises(DatabaseOwnershipError):
            self.queue()
        self.assertEqual(before, self.path.read_bytes())
        self.assertFalse(Path(str(self.path) + '-wal').exists())

    def test_future_schema_refused_without_downgrade(self):
        queue = self.queue()
        queue.close()
        conn = sqlite3.connect(self.path)
        conn.execute('PRAGMA user_version=999')
        conn.close()
        before = self.path.read_bytes()
        with self.assertRaises(DatabaseOwnershipError):
            self.queue()
        self.assertEqual(before, self.path.read_bytes())

    def test_migration_backup_is_private_valid_and_pre_migration(self):
        conn = sqlite3.connect(self.path)
        conn.execute(f'PRAGMA application_id={APPLICATION_ID}')
        conn.close()
        queue = self.queue()
        backup = queue.db.last_migration_backup
        self.assertIsNotNone(backup)
        self.assertEqual(0o600, backup.stat().st_mode & 0o777)
        conn = sqlite3.connect(backup)
        try:
            self.assertEqual('ok', conn.execute('PRAGMA integrity_check').fetchone()[0])
            self.assertEqual(0, conn.execute('PRAGMA user_version').fetchone()[0])
            self.assertEqual([], conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())
        finally:
            conn.close()
        self.assertEqual(0o600, self.path.stat().st_mode & 0o777)

    def test_migration_failure_is_atomic(self):
        with patch.dict(MIGRATIONS, {1: MIGRATIONS[1] + ('INVALID SQL',)}):
            with self.assertRaises(sqlite3.OperationalError):
                self.queue()
        conn = sqlite3.connect(self.path)
        self.assertEqual(0, conn.execute('PRAGMA user_version').fetchone()[0])
        self.assertEqual([], conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())
        conn.close()
        self.assertEqual({}, self.queue().status()['counts'])

    def test_concurrent_first_open_migrates_exactly_once(self):
        barrier = threading.Barrier(6)
        def open_queue(i):
            barrier.wait()
            queue = SQLiteJobQueue(self.path)
            try:
                return queue.enqueue({}, 'same', 'room', 'actor')['duplicate']
            finally:
                queue.close()
        with ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(open_queue, range(6)))
        self.assertEqual(1, results.count(False))
        self.assertEqual({'queued': 1}, self.queue().status()['counts'])

    def test_database_close_idempotent_and_disallows_operations(self):
        queue = self.queue()
        queue.close()
        queue.close()
        with self.assertRaises(RuntimeError):
            queue.get('missing')
        for path in (':memory:', 'file:state?mode=memory'):
            with self.assertRaises(ValueError):
                BridgeDatabase(path)

    def test_listing_filters_and_sanitized_digest_receipt(self):
        queue = self.queue()
        job = self.enqueue(queue, 'secret-event-identifier')
        self.assertNotIn('event_key', job)
        self.assertEqual(64, len(job['event_digest']))
        self.assertEqual(1, len(queue.list(state='queued', room_id='r1')))
        self.assertEqual([], queue.list(room_id='other'))

    def test_wal_startup_retry_is_bounded_and_only_retries_lock_errors(self):
        class LockedConnection:
            def __init__(self, unlock=False):
                self.calls = 0
                self.unlock = unlock
            def execute(self, sql):
                self.calls += 1
                if self.unlock and self.calls > 1:
                    return self
                error = sqlite3.OperationalError('database is locked')
                error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise error
            def fetchone(self):
                return ('wal',)
        database = object.__new__(BridgeDatabase)
        database.connection = LockedConnection(unlock=True)
        database._enable_wal(0.2)
        self.assertEqual(2, database.connection.calls)
        database.connection = LockedConnection()
        before = time.monotonic()
        with self.assertRaises(sqlite3.OperationalError):
            database._enable_wal(0.01)
        self.assertLess(time.monotonic() - before, 0.3)
        class BrokenConnection:
            def execute(self, sql):
                raise sqlite3.OperationalError('not a lock error')
        database.connection = BrokenConnection()
        with self.assertRaisesRegex(sqlite3.OperationalError, 'not a lock error'):
            database._enable_wal(0.2)

    def test_crash_before_enqueue_commit_leaves_no_dedup_reservation(self):
        code = '''
import contextlib,os,sys
from nextcloud_talk_hermes_bridge.job_queue import SQLiteJobQueue
q=SQLiteJobQueue(sys.argv[1])
original=q.db.transaction
@contextlib.contextmanager
def crash_before_commit():
    with original() as conn:
        yield conn
        os._exit(24)
q.db.transaction=crash_before_commit
q.enqueue({'message':'never committed'},'atomic','room','actor')
'''
        result = subprocess.run([sys.executable, '-c', code, str(self.path)], capture_output=True, timeout=10)
        self.assertEqual(24, result.returncode, result.stderr.decode())
        queue = self.queue()
        self.assertEqual({}, queue.status()['counts'])
        receipt = queue.enqueue({}, 'atomic', 'room', 'actor')
        self.assertFalse(receipt['duplicate'])
        self.assertEqual('queued', receipt['state'])

    def test_separate_processes_never_overlap_same_room(self):
        queue = self.queue(max_running=8)
        first = self.enqueue(queue)
        for i in range(7):
            self.enqueue(queue, str(i))
        code = '''
import json,sys
from nextcloud_talk_hermes_bridge.job_queue import SQLiteJobQueue
q=SQLiteJobQueue(sys.argv[1],max_running=8)
j=q.claim(sys.argv[2])
print(json.dumps(j['id'] if j else None))
q.close()
'''
        children = [subprocess.Popen([sys.executable, '-c', code, str(self.path), f'p{i}'],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(6)]
        results = []
        for child in children:
            out, err = child.communicate(timeout=10)
            self.assertEqual(0, child.returncode, err.decode())
            results.append(json.loads(out))
        self.assertEqual([first['id']], [result for result in results if result is not None])

    def test_invalid_configuration_and_worker_lifecycle(self):
        for kwargs in ({'max_pending': 0}, {'max_running': True}, {'max_payload_bytes': -1},
                       {'retry_base_seconds': 0}, {'retry_max_seconds': float('inf')},
                       {'payload_retention_seconds': -1}, {'receipt_retention_seconds': 10},
                       {'payload_retention_seconds': 20, 'receipt_retention_seconds': 10}):
            with self.assertRaises(ValueError):
                self.queue(**kwargs)
        queue = self.queue()
        for kwargs in ({'workers': 0}, {'workers': 3}, {'poll_interval': 0}):
            with self.assertRaises(ValueError):
                WorkerPool(queue, lambda *args: None, **kwargs)
        pool = WorkerPool(queue, lambda *args: None).start()
        self.addCleanup(pool.close)
        with self.assertRaises(RuntimeError):
            pool.start()
        with self.assertRaises(ValueError):
            pool.close(timeout=float('inf'))
        self.assertTrue(pool.close())


if __name__ == '__main__':
    unittest.main()
