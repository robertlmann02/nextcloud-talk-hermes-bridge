"""Offline regression tests for durable ambiguous-native-work room fences."""
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest

from nextcloud_talk_hermes_bridge.job_queue import SQLiteJobQueue, StateConflict, WorkerPool


class RouteFenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='bridge-route-fence-')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'jobs.sqlite3'
        self.queues = []
        self.addCleanup(lambda: [q.close() for q in self.queues])

    def queue(self, **kwargs):
        q = SQLiteJobQueue(self.path, **kwargs)
        self.queues.append(q)
        return q

    def enqueue(self, q, key, room='affected'):
        return q.enqueue({'message': key}, key, room, 'actor')

    def reconcile(self, q, job_id):
        return q.reconcile(job_id, operator_id='operator',
                           evidence='Native owner and descendants verified stopped; effects reviewed.')

    def test_ambiguous_failure_and_cancel_fence_survive_restart_and_prune(self):
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                # Independent database per outcome.
                self.path = Path(self.temp.name) / f'{cancelled}.sqlite3'
                now = [100.0]
                options = dict(clock=lambda: now[0], payload_retention_seconds=1,
                               receipt_retention_seconds=2)
                q = self.queue(**options)
                first = self.enqueue(q, 'native')
                later = self.enqueue(q, 'later')
                q.claim('native-owner')
                if cancelled:
                    q.cancel(first['id'])
                q.fail(first['id'], 'native_timeout_or_unconfirmed_cancel', ambiguous=True)
                before = q.get(first['id'])
                self.assertEqual('cancelled' if cancelled else 'failed', before['state'])
                self.assertTrue(before['needs_review'])
                self.assertIsNone(q.claim('blocked'))
                q.close()
                q = self.queue(**options)
                now[0] = 10000.0
                self.assertEqual({'payloads': 0, 'receipts': 0}, q.prune())
                self.assertEqual(before, q.get(first['id']))
                self.assertIsNone(q.claim('still-blocked'))
                other = self.enqueue(q, 'other', 'healthy')
                self.assertEqual(other['id'], q.claim('healthy-owner')['id'])
                q.complete(other['id'])
                resolved = self.reconcile(q, first['id'])
                self.assertFalse(resolved['needs_review'])
                for field in ('result', 'error', 'state', 'attempts', 'finished_at', 'payload'):
                    self.assertEqual(before[field], resolved[field])
                self.assertEqual(later['id'], q.claim('unblocked')['id'])
                audit = q.get_reconciliation(first['id'])
                self.assertEqual('operator', audit['operator_id'])
                self.assertIn('verified stopped', audit['evidence'])
                q.prune()
                q.close()
                q = self.queue(**options)
                self.assertEqual(audit, q.get_reconciliation(first['id']))

    def test_recovery_fences_room_until_exact_reconciliation(self):
        q = self.queue()
        first = self.enqueue(q, 'native')
        later = self.enqueue(q, 'later')
        q.claim('dead-owner')
        self.assertEqual(1, q.recover_interrupted(['dead-owner']))
        self.assertIsNone(q.claim('blocked'))
        with self.assertRaises(StateConflict):
            self.reconcile(q, later['id'])
        with self.assertRaises(StateConflict):
            self.reconcile(q, '0' * 32)
        self.assertTrue(q.get(first['id'])['needs_review'])
        self.reconcile(q, first['id'])
        self.assertEqual(later['id'], q.claim('ready')['id'])
        with self.assertRaises(StateConflict):
            self.reconcile(q, first['id'])

    def test_reconciliation_validates_exact_id_and_bounded_nonempty_evidence(self):
        q = self.queue()
        first = self.enqueue(q, 'native')
        q.claim('owner')
        q.fail(first['id'], ambiguous=True)
        for evidence in ('', '  \n\t', None, {}, 'x' * 4097, 'é' * 2049):
            with self.subTest(evidence_type=type(evidence), length=len(evidence) if evidence else 0):
                with self.assertRaises(ValueError):
                    q.reconcile(first['id'], operator_id='operator', evidence=evidence)
        for job_id in ('', first['id'][:12], first['id'] + ' ', first['id'].upper(), None):
            with self.assertRaises(ValueError):
                self.reconcile(q, job_id)
        with self.assertRaises(ValueError):
            q.reconcile(first['id'], operator_id='  ', evidence='checked stopped')
        self.assertTrue(q.get(first['id'])['needs_review'])
        self.assertIsNone(q.get_reconciliation(first['id']))

    def test_worker_timeout_or_cancel_exception_does_not_start_later_room_work(self):
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                self.path = Path(self.temp.name) / f'worker-{cancelled}.sqlite3'
                q = self.queue()
                first = self.enqueue(q, 'native')
                later = self.enqueue(q, 'later')
                other = self.enqueue(q, 'other', 'healthy')
                started, release, healthy = threading.Event(), threading.Event(), threading.Event()
                seen = []

                def handler(job, token):
                    seen.append(job['id'])
                    if job['id'] == first['id']:
                        started.set()
                        if not release.wait(3):
                            raise RuntimeError('test release timed out')
                        raise TimeoutError('native settlement unconfirmed')
                    healthy.set()
                    return {'ok': True}

                pool = WorkerPool(q, handler, poll_interval=0.01).start()
                try:
                    self.assertTrue(started.wait(2))
                    if cancelled:
                        q.cancel(first['id'])
                    release.set()
                    self.assertTrue(healthy.wait(2))
                    deadline = time.monotonic() + 2
                    while not q.get(first['id'])['needs_review'] and time.monotonic() < deadline:
                        threading.Event().wait(0.01)
                    self.assertTrue(q.get(first['id'])['needs_review'])
                    self.assertEqual('queued', q.get(later['id'])['state'])
                    self.assertIn(other['id'], seen)
                    self.assertNotIn(later['id'], seen)
                finally:
                    release.set()
                    self.assertTrue(pool.close())
                self.assertIsNone(q.claim('after-pool'))
                self.reconcile(q, first['id'])
                self.assertEqual(later['id'], q.claim('reconciled')['id'])

    def test_reconciliation_preserves_prior_result_and_ambiguous_delivery(self):
        q = self.queue()
        first = self.enqueue(q, 'native')
        q.claim('owner')
        q.reserve_delivery('post', {'text': 'partial'}, job_id=first['id'])
        q.mark_delivery_ambiguous('post')
        # Legacy/imported review receipts may already contain a partial result.
        with q.db.transaction() as conn:
            conn.execute('UPDATE jobs SET result=? WHERE id=?', ('{"partial":"keep"}', first['id']))
        q.fail(first['id'], 'ambiguous_native_work', ambiguous=True)
        original = q.get(first['id'])
        delivery = q.get_delivery('post')
        self.reconcile(q, first['id'])
        reconciled = q.get(first['id'])
        self.assertEqual({'partial': 'keep'}, reconciled['result'])
        for key in original:
            if key not in ('needs_review', 'updated_at'):
                self.assertEqual(original[key], reconciled[key])
        self.assertEqual(delivery, q.get_delivery('post'))
        self.assertFalse(q.reserve_delivery('post', {'text': 'partial'}, job_id=first['id'])['created'])

    def test_audit_write_failure_cannot_clear_fence(self):
        q = self.queue()
        first = self.enqueue(q, 'native')
        self.enqueue(q, 'later')
        q.claim('owner')
        q.fail(first['id'], ambiguous=True)
        with q.db.transaction() as conn:
            conn.execute('''CREATE TRIGGER reject_reconciliation BEFORE INSERT ON job_reconciliations
                BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END''')
        with self.assertRaises(sqlite3.IntegrityError):
            self.reconcile(q, first['id'])
        self.assertTrue(q.get(first['id'])['needs_review'])
        self.assertIsNone(q.get_reconciliation(first['id']))
        self.assertIsNone(q.claim('blocked'))


if __name__ == '__main__':
    unittest.main()
