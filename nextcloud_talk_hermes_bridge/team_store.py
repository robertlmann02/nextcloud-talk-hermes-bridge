"""Assignment metadata and authenticated owner ledger; native Kanban owns work."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid


class InstructionReplay(Exception):
    """A committed control has a receipt and must not execute again."""


class TeamStore:
    def __init__(self, path: Path):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        os.chmod(path, 0o600)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('''CREATE TABLE IF NOT EXISTS assignments (
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, event_key TEXT UNIQUE NOT NULL,
            state TEXT NOT NULL, created REAL NOT NULL, calls INTEGER NOT NULL DEFAULT 0,
            reserved_tokens INTEGER NOT NULL DEFAULT 0, input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0, task_ids TEXT NOT NULL DEFAULT '[]',
            error TEXT NOT NULL DEFAULT '', revision_of TEXT NOT NULL DEFAULT '')''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS owner_knowledge (
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, actor TEXT NOT NULL,
            kind TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL,
            state TEXT NOT NULL, external_id TEXT NOT NULL DEFAULT '', created REAL NOT NULL)''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS instruction_events (
            scope TEXT NOT NULL, event_key TEXT NOT NULL, PRIMARY KEY(scope,event_key))''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS instruction_results (
            scope TEXT NOT NULL, event_key TEXT NOT NULL, outcome TEXT NOT NULL,
            PRIMARY KEY(scope,event_key))''')
        # A crashed approval cannot be silently replayed into provider storage.
        self.db.execute("UPDATE owner_knowledge SET state='needs_review' WHERE state='pending'")
        self.db.commit()

    def knowledge(self, scope):
        with self.lock:
            return [dict(row) for row in self.db.execute(
                'SELECT * FROM owner_knowledge WHERE scope=? ORDER BY created,id', (scope.key,))]

    def _claim_instruction(self, scope, event_key):
        # Commit with the mutation, including no-op writes of the current value.
        # Keep receipts independent of removed or superseded preferences.
        return self.db.execute('INSERT OR IGNORE INTO instruction_events VALUES (?,?)',
                               (scope.key, event_key)).rowcount == 1

    def _instruction_result(self, scope, event_key, outcome=None):
        if not event_key:
            return
        if outcome is None:
            row = self.db.execute('SELECT outcome FROM instruction_results WHERE scope=? AND event_key=?',
                                  (scope.key, event_key)).fetchone()
            raise InstructionReplay(row[0] if row else 'Already processed')
        self.db.execute('INSERT INTO instruction_results VALUES (?,?,?)', (scope.key, event_key, outcome))

    def add_knowledge(self, scope, kind, role, content, *, event_key=None):
        if kind not in {'fact', 'instruction'} or not isinstance(content, str) or not content.strip() or len(content) > (8000 if kind == 'fact' else 2000):
            raise ValueError('team_knowledge_size_or_kind')
        with self.lock, self.db:
            if kind == 'instruction' and event_key and not self._claim_instruction(scope, event_key):
                self._instruction_result(scope, event_key)
            rows = self.knowledge(scope)
            old = next((r for r in rows if (r['kind'], r['role'], r['content']) == (kind, role, content)
                        and r['state'] != 'removed'), None)
            if old:
                if kind == 'instruction':
                    self._instruction_result(scope, event_key, old['id'])
                return old, True
            remaining = [r for r in rows if r['state'] != 'removed'
                         and not (kind == 'instruction' and r['kind'] == 'instruction' and r['role'] == role)]
            if len(remaining) >= 64:
                raise RuntimeError('team_knowledge_capacity')
            if kind == 'instruction':
                # One bounded preference per specialist; replacement is explicit.
                self.db.execute("UPDATE owner_knowledge SET state='removed' WHERE scope=? AND kind='instruction' AND role=?",
                                (scope.key, role))
            key = uuid.uuid4().hex
            state = 'pending' if kind == 'fact' else 'active'
            self.db.execute('INSERT INTO owner_knowledge(id,scope,actor,kind,role,content,state,created) VALUES(?,?,?,?,?,?,?,?)',
                            (key, scope.key, scope.actor, kind, role, content, state, time.time()))
            if kind == 'instruction':
                self._instruction_result(scope, event_key, key)
            return next(r for r in self.knowledge(scope) if r['id'] == key), False

    def finish_fact(self, scope, key, external_id=''):
        with self.lock, self.db:
            cursor = self.db.execute("UPDATE owner_knowledge SET state=?,external_id=? WHERE scope=? AND id=? AND kind='fact' AND state='pending'",
                                    ('active' if external_id else 'needs_review', external_id, scope.key, key))
            if cursor.rowcount != 1:
                raise PermissionError('team_knowledge_not_found_or_denied')

    def forget_instruction(self, scope, key, *, event_key=None):
        with self.lock, self.db:
            if event_key and not self._claim_instruction(scope, event_key):
                self._instruction_result(scope, event_key)
            cursor = self.db.execute("UPDATE owner_knowledge SET state='removed' WHERE scope=? AND id=? AND kind='instruction'",
                                    (scope.key, key))
            if cursor.rowcount != 1:
                raise PermissionError('team_knowledge_not_found_or_denied')
            self._instruction_result(scope, event_key, key)
            return True

    def standing_instruction(self, scope, role):
        return '\n'.join(r['content'] for r in self.knowledge(scope)
                         if r['kind'] == 'instruction' and r['role'] == role and r['state'] == 'active')

    def create(self, scope, event_key, revision_of=''):
        with self.lock, self.db:
            old = self.db.execute('SELECT * FROM assignments WHERE event_key=?', (event_key,)).fetchone()
            if old:
                if old['scope'] != scope.key:
                    raise PermissionError('team_scope_denied')
                return self.get(scope, old['id']), True
            assignment_id = uuid.uuid4().hex
            self.db.execute('INSERT INTO assignments(id,scope,event_key,state,created,revision_of) VALUES(?,?,?,?,?,?)',
                            (assignment_id, scope.key, event_key, 'preparing', time.time(), revision_of))
            return self.get(scope, assignment_id), False

    def get(self, scope, assignment_id):
        with self.lock:
            row = self.db.execute('SELECT * FROM assignments WHERE id=? AND scope=?', (assignment_id, scope.key)).fetchone()
            if row is None:
                raise PermissionError('team_assignment_not_found_or_denied')
            result = dict(row)
            result['task_ids'] = json.loads(result['task_ids'])
            return result

    def update(self, scope, assignment_id, **fields):
        allowed = {'state', 'task_ids', 'error'}
        if set(fields) - allowed or not fields:
            raise ValueError('invalid_team_update')
        with self.lock, self.db:
            self.get(scope, assignment_id)
            values = [json.dumps(value) if key == 'task_ids' else value for key, value in fields.items()]
            sql = ','.join(key + '=?' for key in fields)
            self.db.execute('UPDATE assignments SET ' + sql + ' WHERE id=? AND scope=?', (*values, assignment_id, scope.key))

    def reserve(self, scope, assignment_id, tokens, *, max_calls, token_budget):
        with self.lock, self.db:
            row = self.get(scope, assignment_id)
            if row['state'] != 'running' or row['calls'] >= max_calls or row['reserved_tokens'] + tokens > token_budget:
                raise RuntimeError('team_budget_exhausted')
            self.db.execute('UPDATE assignments SET calls=calls+1,reserved_tokens=reserved_tokens+? WHERE id=? AND scope=?',
                            (tokens, assignment_id, scope.key))

    def record_usage(self, scope, assignment_id, input_tokens, output_tokens):
        with self.lock, self.db:
            self.get(scope, assignment_id)
            self.db.execute('UPDATE assignments SET input_tokens=input_tokens+?,output_tokens=output_tokens+? WHERE id=? AND scope=?',
                            (input_tokens, output_tokens, assignment_id, scope.key))

    def interrupted(self):
        with self.lock, self.db:
            rows = [dict(row) for row in self.db.execute("SELECT * FROM assignments WHERE state IN ('preparing','running','delivering','cancelling')")]
            self.db.execute("UPDATE assignments SET state='needs_review',error='restart_interrupted' WHERE state IN ('preparing','running','delivering','cancelling')")
            return rows

    def close(self):
        with self.lock:
            self.db.close()
