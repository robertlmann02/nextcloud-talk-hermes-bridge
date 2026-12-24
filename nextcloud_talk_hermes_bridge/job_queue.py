"""Durable, bounded, room-ordered jobs and conservative delivery receipts.

No implicit startup recovery: opening a second connection must not interrupt a
live worker. Call recover_interrupted only with the service quiescent, or with
an explicit list of owners confirmed dead. Running jobs NEVER auto-retry.

Handler contract: handler(job_dict, cancellation_token) -> JSON-compatible
result. Handlers must cooperate with cancellation and enforce subprocess/network
deadlines. Python cannot safely kill an arbitrary blocked handler thread.
"""
import hashlib
import json
import math
import threading
import time
import uuid

from .database import BridgeDatabase

TERMINAL_STATES = frozenset(('succeeded', 'failed', 'cancelled', 'interrupted'))


class QueueFull(RuntimeError):
    pass


# Positive settlement evidence, written only by the typed final-failure path.
_SETTLED_RESULT = '{"execution":"settled"}'


class TeamRejected(RuntimeError):
    """A specialist request was rejected before any work was admitted."""


class RequiredMemoryUnavailable(RuntimeError):
    """Local context setup failed before model execution."""


class FinalDeliveryFailed(RuntimeError):
    """Execution is settled; only final delivery requires review. Never retry."""


class StateConflict(RuntimeError):
    pass


def _json(value, limit):
    encoded = json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    if len(encoded.encode('utf-8')) > limit:
        raise ValueError('Payload/result exceeds byte limit')
    return encoded


def _identifier(value, name):
    if not isinstance(value, str) or not value or len(value.encode('utf-8')) > 4096:
        raise ValueError(f'{name} must be a nonempty bounded string')
    return value


def _job(row):
    if row is None:
        return None
    result = dict(row)
    for key in ('payload', 'result'):
        if result[key] is not None:
            result[key] = json.loads(result[key])
    result['job_id'] = result['id']
    result['idempotent'] = bool(result['idempotent'])
    result['cancel_requested'] = bool(result['cancel_requested'])
    result['needs_review'] = bool(result['needs_review'])
    return result


class SQLiteJobQueue:
    def __init__(self, path, *, max_pending=128, max_running=2,
                 max_payload_bytes=262144, max_delivery_bytes=None, busy_timeout_ms=5000,
                 retry_base_seconds=1.0, retry_max_seconds=60.0,
                 payload_retention_seconds=None, receipt_retention_seconds=None,
                 clock=time.time):
        if any(type(v) is not int or v < 1 for v in (max_pending, max_running, max_payload_bytes)):
            raise ValueError('Queue bounds must be positive integers')
        if not (math.isfinite(retry_base_seconds) and math.isfinite(retry_max_seconds)
                and 0 < retry_base_seconds <= retry_max_seconds):
            raise ValueError('Invalid retry bounds')
        for retention in (payload_retention_seconds, receipt_retention_seconds):
            if retention is not None and (not math.isfinite(retention) or retention < 0):
                raise ValueError('Retention must be finite and nonnegative')
        if (receipt_retention_seconds is not None and
                (payload_retention_seconds is None or receipt_retention_seconds < payload_retention_seconds)):
            raise ValueError('Receipt retention must not be shorter than payload retention')
        self.max_pending, self.max_running = max_pending, max_running
        self.max_payload_bytes = max_payload_bytes
        if max_delivery_bytes is not None and (type(max_delivery_bytes) is not int or max_delivery_bytes < 1):
            raise ValueError('Delivery bound must be a positive integer')
        self.max_delivery_bytes = max_payload_bytes if max_delivery_bytes is None else max_delivery_bytes
        self.retry_base_seconds, self.retry_max_seconds = retry_base_seconds, retry_max_seconds
        self.payload_retention_seconds = payload_retention_seconds
        self.receipt_retention_seconds = receipt_retention_seconds
        self.clock = clock
        self._wake = threading.Event()
        self.db = BridgeDatabase(path, busy_timeout_ms=busy_timeout_ms)
        try:
            with self.db.transaction() as conn:
                conn.execute('INSERT OR IGNORE INTO queue_settings VALUES (1,?,?)', (max_pending, max_running))
                settings = conn.execute('SELECT * FROM queue_settings').fetchone()
                if (settings['max_pending'], settings['max_running']) != (max_pending, max_running):
                    raise ValueError('Queue bounds differ from persisted configuration')
                # Queue-local, additive audit extension: deliberately no cascading
                # foreign key, so receipt pruning cannot erase reconciliation.
                conn.execute('''CREATE TABLE IF NOT EXISTS job_reconciliations (
                    job_id TEXT PRIMARY KEY,
                    room_id TEXT NOT NULL,
                    operator_id TEXT NOT NULL,
                    evidence TEXT NOT NULL,
                    reconciled_at REAL NOT NULL,
                    prior_state TEXT NOT NULL)''')
        except BaseException:
            self.db.close()
            raise

    def enqueue(self, payload, event_key, room_id, actor_id, *, idempotent=False, max_attempts=1,
                strict_payload=False):
        if type(strict_payload) is not bool:
            raise ValueError('strict_payload must be boolean')
        event_digest = hashlib.sha256(_identifier(event_key, 'event_key').encode()).hexdigest()
        _identifier(room_id, 'room_id')
        _identifier(actor_id, 'actor_id')
        if type(max_attempts) is not int or not 1 <= max_attempts <= 100:
            raise ValueError('max_attempts must be between 1 and 100')
        if not idempotent and max_attempts != 1:
            raise ValueError('Only explicitly idempotent jobs may retry')
        encoded = _json(payload, self.max_payload_bytes)
        now = self.clock()
        with self.db.transaction() as conn:
            existing = conn.execute('SELECT * FROM jobs WHERE event_digest=?', (event_digest,)).fetchone()
            if existing:
                receipt = _job(existing)
                # Stable event identifiers may never alias a different principal.
                if receipt['room_id'] != room_id or receipt['actor_id'] != actor_id:
                    raise StateConflict('Event key belongs to another room/actor')
                if strict_payload and receipt['payload'] != payload:
                    raise StateConflict('Event key has different normalized content')
                receipt['duplicate'] = True
                return receipt
            pending = conn.execute("SELECT count(*) FROM jobs WHERE state='queued'").fetchone()[0]
            if pending >= self.max_pending:
                raise QueueFull('Pending queue capacity reached')
            job_id = uuid.uuid4().hex
            conn.execute('''INSERT INTO jobs
                (id,event_digest,room_id,actor_id,payload,state,created_at,updated_at,available_at,idempotent,max_attempts)
                VALUES (?,?,?,?,?,'queued',?,?,?,?,?)''',
                (job_id, event_digest, room_id, actor_id, encoded, now, now, now, int(bool(idempotent)), max_attempts))
            receipt = _job(conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone())
            receipt['duplicate'] = False
        self._wake.set()
        return receipt

    def claim(self, worker_id):
        _identifier(worker_id, 'worker_id')
        now = self.clock()
        with self.db.transaction() as conn:
            if conn.execute("SELECT count(*) FROM jobs WHERE state='running'").fetchone()[0] >= self.max_running:
                return None
            row = conn.execute('''SELECT j.* FROM jobs j
                WHERE j.state='queued' AND j.needs_review=0 AND j.available_at<=? AND NOT EXISTS
                (SELECT 1 FROM jobs earlier WHERE earlier.room_id=j.room_id
                 AND ((earlier.needs_review=1 AND NOT
                       (earlier.state='failed' AND earlier.error IS 'final_delivery_unconfirmed'
                        AND earlier.result IS ?)) OR
                      (earlier.sequence<j.sequence AND earlier.state IN ('queued','running'))))
                ORDER BY j.sequence LIMIT 1''', (now, _SETTLED_RESULT)).fetchone()
            if row is None:
                return None
            conn.execute("""UPDATE jobs SET state='running',worker_id=?,started_at=?,updated_at=?,
                         attempts=attempts+1 WHERE id=? AND state='queued'""", (worker_id, now, now, row['id']))
            return _job(conn.execute('SELECT * FROM jobs WHERE id=?', (row['id'],)).fetchone())

    def _running(self, conn, job_id, worker_id):
        row = conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
        if row is None or row['state'] != 'running':
            raise StateConflict('Job is not running')
        if worker_id is not None and row['worker_id'] != worker_id:
            raise StateConflict('Job belongs to another worker')
        return row

    def complete(self, job_id, result=None, *, worker_id=None):
        encoded = _json(result, self.max_payload_bytes)
        now = self.clock()
        with self.db.transaction() as conn:
            self._running(conn, job_id, worker_id)
            conn.execute("UPDATE jobs SET state='succeeded',result=?,finished_at=?,updated_at=? WHERE id=?",
                         (encoded, now, now, job_id))
        self._wake.set()
        return self.get(job_id)

    def fail_final_delivery(self, job_id, worker_id):
        # Keep review/retention protection, but record positive settlement
        # atomically. Neither exception strings nor old receipts prove it.
        now = self.clock()
        with self.db.transaction() as conn:
            self._running(conn, job_id, worker_id)
            conn.execute('''UPDATE jobs SET state='failed',error='final_delivery_unconfirmed',
                needs_review=1,result=?,finished_at=?,updated_at=?,
                worker_id=NULL WHERE id=?''', (_SETTLED_RESULT, now, now, job_id))
        self._wake.set()

    def fail(self, job_id, error='execution failed', *, retryable=False, ambiguous=False, worker_id=None):
        # Persist only a bounded diagnostic code; callers must not supply secrets.
        error = str(error)[:1024]
        now = self.clock()
        with self.db.transaction() as conn:
            row = self._running(conn, job_id, worker_id)
            pending = conn.execute("SELECT count(*) FROM jobs WHERE state='queued'").fetchone()[0]
            retry = (retryable and not ambiguous and row['idempotent'] and not row['cancel_requested']
                     and row['attempts'] < row['max_attempts'] and pending < self.max_pending)
            state = 'queued' if retry else ('cancelled' if row['cancel_requested'] else 'failed')
            delay = min(self.retry_max_seconds, self.retry_base_seconds * 2 ** min(row['attempts'] - 1, 60))
            conn.execute('''UPDATE jobs SET state=?,error=?,needs_review=?,updated_at=?,
                available_at=?,finished_at=?,worker_id=NULL WHERE id=?''',
                (state, error, int(bool(ambiguous)), now, now + delay if retry else now,
                 None if retry else now, job_id))
        self._wake.set()
        return self.get(job_id)

    def cancel(self, job_id, *, room_id=None, actor_id=None):
        now = self.clock()
        with self.db.transaction() as conn:
            row = conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row is None:
                return False
            if ((room_id is not None and room_id != row['room_id']) or
                    (actor_id is not None and actor_id != row['actor_id'])):
                return False
            if row['state'] not in ('queued', 'running'):
                return False
            # Running cancellation is a request, NOT slot release. The handler
            # must stop before a following same-room job can start.
            conn.execute('''UPDATE jobs SET cancel_requested=1,state=?,updated_at=?,finished_at=? WHERE id=?''',
                         ('cancelled' if row['state'] == 'queued' else 'running', now,
                          now if row['state'] == 'queued' else None, job_id))
        self._wake.set()
        return True

    def acknowledge_cancel(self, job_id, *, worker_id=None):
        with self.db.transaction() as conn:
            self._running(conn, job_id, worker_id)
            now = self.clock()
            conn.execute("""UPDATE jobs SET state='cancelled',cancel_requested=1,updated_at=?,finished_at=?
                            WHERE id=?""", (now, now, job_id))
        self._wake.set()
        return self.get(job_id)

    def get(self, job_id):
        with self.db.transaction() as conn:
            return _job(conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone())

    def reconcile(self, job_id, *, operator_id, evidence):
        """Operator-only release after externally verifying native work settled.

        This is a local maintenance API, NOT a chat command or authorization
        check. The caller must authenticate the operator and verify native
        owner/descendant settlement and external effects before using it.
        Evidence must be a bounded nonsecret summary/reference. Never infers
        settlement from an exit code, elapsed time, or cancellation request.
        Only the exact terminal job's review bit is cleared; its original
        state/result/error and all delivery receipts remain unchanged.
        """
        if (not isinstance(job_id, str) or len(job_id) != 32 or
                any(c not in '0123456789abcdef' for c in job_id)):
            raise ValueError('job_id must be the exact 32-character job ID')
        for value, name in ((operator_id, 'operator_id'), (evidence, 'evidence')):
            _identifier(value, name)
            if not value.strip():
                raise ValueError(f'{name} must not be blank')
        now = self.clock()
        with self.db.transaction() as conn:
            row = conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row is None or row['state'] not in TERMINAL_STATES or not row['needs_review']:
                raise StateConflict('Exact terminal job requiring review not found')
            conn.execute('''INSERT INTO job_reconciliations
                (job_id,room_id,operator_id,evidence,reconciled_at,prior_state)
                VALUES (?,?,?,?,?,?)''',
                (job_id, row['room_id'], operator_id, evidence, now, row['state']))
            conn.execute('UPDATE jobs SET needs_review=0,updated_at=? WHERE id=?', (now, job_id))
            result = _job(conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone())
        self._wake.set()
        return result

    def get_reconciliation(self, job_id):
        """Read the durable operator audit, including after job receipt expiry."""
        with self.db.transaction() as conn:
            row = conn.execute('SELECT * FROM job_reconciliations WHERE job_id=?', (job_id,)).fetchone()
            return dict(row) if row else None

    def list(self, *, state=None, room_id=None, actor_id=None, newest=False, limit=100):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('limit must be between 1 and 1000')
        clauses, values = [], []
        for key, value in (('state', state), ('room_id', room_id), ('actor_id', actor_id)):
            if value is not None:
                clauses.append(key + '=?')
                values.append(value)
        where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
        order = ' DESC' if newest else ' ASC'
        with self.db.transaction() as conn:
            return [_job(row) for row in conn.execute(
                'SELECT * FROM jobs' + where + ' ORDER BY sequence' + order + ' LIMIT ?', (*values, limit))]

    def status(self):
        with self.db.transaction() as conn:
            counts = {row[0]: row[1] for row in conn.execute('SELECT state,count(*) FROM jobs GROUP BY state')}
        return {'counts': counts, 'max_pending': self.max_pending, 'max_running': self.max_running}

    def recover_interrupted(self, worker_ids=None):
        """Fence dead owners. Requires externally verified owner death/quiescence.

        No leases or time-based retries: a slow process is not a dead process.
        This method is intentionally NEVER called by the constructor/pool.
        """
        where, values = "state='running'", []
        if worker_ids is not None:
            values = list(worker_ids)
            if not values:
                return 0
            where += ' AND worker_id IN (' + ','.join('?' for _ in values) + ')'
        now = self.clock()
        with self.db.transaction() as conn:
            conn.execute("""UPDATE deliveries SET state='ambiguous',updated_at=?
                WHERE state='pending' AND job_id IN (SELECT id FROM jobs WHERE """ + where + ')', (now, *values))
            changed = conn.execute("""UPDATE jobs SET state='interrupted',needs_review=1,
                error='interrupted_owner_needs_review',updated_at=?,finished_at=? WHERE """ + where,
                (now, now, *values)).rowcount
        self._wake.set()
        return changed

    def reserve_delivery(self, delivery_id, payload, *, job_id=None):
        """Return created=True ONLY to the one caller allowed to send/upload.

        Reusing an existing pending/sent/ambiguous ID never grants permission to
        send. Use a separate stable ID per external side effect (upload/post).
        """
        _identifier(delivery_id, 'delivery_id')
        digest = hashlib.sha256(_json(payload, self.max_delivery_bytes).encode()).hexdigest()
        now = self.clock()
        with self.db.transaction() as conn:
            existing = conn.execute('SELECT * FROM deliveries WHERE id=?', (delivery_id,)).fetchone()
            if existing:
                if existing['payload_digest'] != digest or (job_id is not None and existing['job_id'] != job_id):
                    raise StateConflict('Delivery ID reused with different content/job')
                return dict(existing, created=False)
            conn.execute("INSERT INTO deliveries VALUES (?,?,?,'pending',?,?,NULL)",
                         (delivery_id, job_id, digest, now, now))
            return dict(conn.execute('SELECT * FROM deliveries WHERE id=?', (delivery_id,)).fetchone(), created=True)

    def mark_delivery_sent(self, delivery_id, remote_id=None):
        """Commit an unambiguous transport receipt. No retries of lost replies."""
        with self.db.transaction() as conn:
            changed = conn.execute("""UPDATE deliveries SET state='sent',remote_id=?,updated_at=?
                WHERE id=? AND state='pending'""", (str(remote_id)[:4096] if remote_id is not None else None,
                                                    self.clock(), delivery_id)).rowcount
            if not changed:
                raise StateConflict('Delivery is not pending')
        return self.get_delivery(delivery_id)

    def mark_delivery_ambiguous(self, delivery_id):
        with self.db.transaction() as conn:
            changed = conn.execute("UPDATE deliveries SET state='ambiguous',updated_at=? WHERE id=? AND state='pending'",
                                   (self.clock(), delivery_id)).rowcount
            if not changed:
                raise StateConflict('Delivery is not pending')
        return self.get_delivery(delivery_id)

    def get_delivery(self, delivery_id):
        with self.db.transaction() as conn:
            row = conn.execute('SELECT * FROM deliveries WHERE id=?', (delivery_id,)).fetchone()
            return dict(row) if row else None

    def prune(self):
        """Opt-in terminal data expiry. Delivery digests remain indefinitely.

        Expiring receipt rows also ends inbound replay protection; operators
        must choose a horizon longer than the upstream event replay window.
        """
        now = self.clock()
        payloads = receipts = 0
        with self.db.transaction() as conn:
            if self.payload_retention_seconds is not None:
                payloads = conn.execute('''UPDATE jobs SET payload=NULL,result=NULL,error=NULL
                    WHERE needs_review=0 AND finished_at IS NOT NULL AND finished_at<=? AND payload IS NOT NULL''',
                    (now - self.payload_retention_seconds,)).rowcount
            if self.receipt_retention_seconds is not None:
                receipts = conn.execute('DELETE FROM jobs WHERE needs_review=0 AND finished_at IS NOT NULL AND finished_at<=?',
                                        (now - self.receipt_retention_seconds,)).rowcount
        return {'payloads': payloads, 'receipts': receipts}

    def close(self):
        self._wake.set()
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class CancellationToken:
    """Event-compatible cooperative token including durable remote cancellation."""
    def __init__(self, queue, job_id, stop):
        self.queue, self.job_id, self.stop = queue, job_id, stop

    def is_set(self):
        if self.stop.is_set():
            return True
        job = self.queue.get(self.job_id)
        return job is None or job['state'] != 'running' or job['cancel_requested']

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + timeout
        while not self.is_set():
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                return False
            self.stop.wait(0.1 if remaining is None else min(0.1, remaining))
        return True


class WorkerPool:
    """Fixed threads, no per-job timers, bounded shutdown and explicit lifecycle.

    close() returns False if a noncooperative handler remains alive. In that
    case do NOT close the queue or recover the worker until it has really died.
    The pool never closes a caller-owned queue.
    """
    def __init__(self, queue, handler, *, workers=None, poll_interval=0.25):
        workers = queue.max_running if workers is None else workers
        if type(workers) is not int or not 1 <= workers <= queue.max_running:
            raise ValueError('Worker count must fit the global execution bound')
        if not math.isfinite(poll_interval) or not 0.01 <= poll_interval <= 60:
            raise ValueError('Invalid polling interval')
        self.queue, self.handler, self.poll_interval = queue, handler, poll_interval
        self._stop = threading.Event()
        self._threads = []
        self._prefix = uuid.uuid4().hex
        self._workers = workers
        self._lock = threading.Lock()
        self._started = False
        self._errors = []

    @property
    def errors(self):
        with self._lock:
            return list(self._errors)

    def start(self):
        with self._lock:
            if self._started or self._stop.is_set():
                raise RuntimeError('Pool already started or closed')
            self._started = True
            for index in range(self._workers):
                thread = threading.Thread(target=self._run, args=(f'{self._prefix}:{index}',),
                                          name=f'bridge-job-{index}', daemon=True)
                self._threads.append(thread)
                thread.start()
        return self

    def _run(self, worker_id):
        while not self._stop.is_set():
            # Clear BEFORE claiming so an enqueue after the claim wakes us.
            self.queue._wake.clear()
            try:
                job = self.queue.claim(worker_id)
                if job is None:
                    self.queue._wake.wait(self.poll_interval)
                    continue
                token = CancellationToken(self.queue, job['id'], self._stop)
                try:
                    if token.is_set():
                        self.queue.acknowledge_cancel(job['id'], worker_id=worker_id)
                        continue
                    result = self.handler(job, token)
                except TeamRejected:
                    self.queue.fail(job['id'], 'team_assignment_rejected', worker_id=worker_id)
                except RequiredMemoryUnavailable:
                    self.queue.fail(job['id'], 'required_memory_unavailable', worker_id=worker_id)
                except FinalDeliveryFailed:
                    self.queue.fail_final_delivery(job['id'], worker_id)
                except Exception:
                    # Never infer retry safety from arbitrary handler errors.
                    if self._stop.is_set():
                        self.queue.recover_interrupted([worker_id])
                    else:
                        self.queue.fail(job['id'], 'handler_exception', ambiguous=True, worker_id=worker_id)
                else:
                    # Cancellation/shutdown can return partial work; do not
                    # advertise that partial result as successful execution.
                    if self.queue.get(job['id'])['cancel_requested']:
                        self.queue.acknowledge_cancel(job['id'], worker_id=worker_id)
                    elif self._stop.is_set():
                        # A cooperative handler may have returned partial work
                        # because shutdown set its token. Do not claim success.
                        self.queue.recover_interrupted([worker_id])
                    else:
                        self.queue.complete(job['id'], result, worker_id=worker_id)
            except Exception:
                # Bounded metadata, never exception strings/payloads. Any job
                # left running is conservatively recoverable as interrupted.
                with self._lock:
                    self._errors[:] = (self._errors + ['worker_state_error'])[-32:]
                self._stop.wait(self.poll_interval)

    def close(self, timeout=5.0):
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError('timeout must be finite and nonnegative')
        self._stop.set()
        self.queue._wake.set()
        deadline = time.monotonic() + timeout
        for thread in self._threads:
            thread.join(max(0, deadline - time.monotonic()))
        return not any(thread.is_alive() for thread in self._threads)

    def join(self, timeout=5.0):
        return self.close(timeout)


def create_worker_pool(queue, handler, **kwargs):
    """Bridge integration seam; creates and starts no more than fixed workers."""
    return WorkerPool(queue, handler, **kwargs).start()
