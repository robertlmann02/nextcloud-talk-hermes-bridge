"""Isolated native Kanban API adapter; never starts the global dispatcher.

The small trusted API subprocess deliberately has a blank Hermes home, no hooks,
no credentials, and an explicit DB path. Worker processes never receive this API.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


class TeamKanban:
    def __init__(self, config, state_dir):
        self.config = config
        self.root = Path(state_dir) / 'boards'
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def _call(self, scope, operation, **arguments):
        directory = self.root / scope.key
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        (directory / 'tmp').mkdir(exist_ok=True, mode=0o700)
        env = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'HOME': str(directory),
               'HERMES_HOME': str(directory / 'native-home'),
               'TMPDIR': str(directory / 'tmp'),
               'HERMES_INSTALL_STATE_DIR': str(directory / 'install-state'),
               'HERMES_RUNTIME_DIR': str(directory / 'native-runtime'),
               'HERMES_DISABLE_LAZY_INSTALLS': '1', 'HERMES_SAFE_MODE': '1', 'PYTHONDONTWRITEBYTECODE': '1',
               'HERMES_KANBAN_BUSY_TIMEOUT_MS': '5000'}
        request = {'runtime_root': str(self.config.runtime_root), 'db': str(directory / 'kanban.db'),
                   'operation': operation, 'arguments': arguments}
        if operation == 'approve_fact':
            request.update(scope_key=scope.key, actor=scope.actor,
                           profile_home=str(self.config.profile_home),
                           state_dir=str(self.root.parent / 'workers'),
                           ledger=str(self.root.parent / 'assignments.db'))
        result = subprocess.run([self.config.python_executable, '-I', '-B', str(Path(__file__).resolve())],
                                input=json.dumps(request), capture_output=True, text=True,
                                timeout=30, env=env, cwd=directory)
        if result.returncode:
            raise RuntimeError('team_native_kanban_failed')
        try:
            return json.loads(result.stdout)
        except (ValueError, TypeError) as exc:
            raise RuntimeError('team_native_kanban_invalid_result') from exc

    def create(self, scope, assignment_id, roles, prompt, parents=()):
        return self._call(scope, 'create', assignment_id=assignment_id, roles=list(roles), prompt=prompt, parents=list(parents))

    def inspect(self, scope, task_ids):
        return self._call(scope, 'inspect', task_ids=list(task_ids))

    def claim(self, scope, task_id, timeout):
        return self._call(scope, 'claim', task_id=task_id, timeout=timeout)

    def complete(self, scope, task_id, run_id, text, usage):
        return self._call(scope, 'complete', task_id=task_id, run_id=run_id, text=text, usage=usage)

    def fence(self, scope, task_ids, reason):
        return self._call(scope, 'fence', task_ids=list(task_ids), reason=reason)

    def approve_fact(self, scope, ledger_id):
        """Engine-only operation: no approval boolean or content from a model."""
        result = self._call(scope, 'approve_fact', ledger_id=ledger_id)
        if not isinstance(result, str) or not result.strip() or len(result) > 256:
            raise RuntimeError('team_fact_invalid_receipt')
        return result


def _approve_fact(request):
    # This helper runs ONLY in the sanitized subprocess, never in the bridge.
    import sqlite3
    import contextlib
    connection = sqlite3.connect(Path(request['ledger']).absolute().as_uri() + '?mode=ro', uri=True)
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute("SELECT * FROM owner_knowledge WHERE id=? AND scope=? AND actor=? AND kind='fact' AND state='pending'",
                                 (request['arguments']['ledger_id'], request['scope_key'], request['actor'])).fetchone()
        if row is None:
            raise PermissionError('team_fact_approval_denied')
    finally:
        connection.close()
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from nextcloud_talk_hermes_bridge.team_memory import ApprovedProjectFacts, load_mann_provider_class
    home = Path(os.environ['HERMES_HOME'])
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Native/provider discovery may log. Keep the one-result protocol clean.
    with open(os.devnull, 'w') as sink, contextlib.redirect_stdout(sink):
        provider = load_mann_provider_class(Path(request['profile_home']))
        facts = ApprovedProjectFacts(provider, Path(request['state_dir']), request['scope_key'], home)
        try:
            return facts.add(row['content'], owner_approved=True, approved_by=row['actor'])
        finally:
            facts.close()


def _main():
    os.umask(0o077)
    request = json.load(sys.stdin)
    sys.path.insert(0, request['runtime_root'])
    if request['operation'] == 'approve_fact':
        json.dump(_approve_fact(request), sys.stdout)
        return
    from hermes_cli import kanban_db as kb
    from hermes_cli.kanban_db_connect import connect
    connection = connect(db_path=Path(request['db']))
    try:
        args = request['arguments']
        operation = request['operation']
        if operation == 'create':
            ids = []
            with kb.write_txn(connection):
                for role in args['roles']:
                    # First role researches; downstream drafts share that factual
                    # handoff, not each other's copy. Revision parents are explicit.
                    parents = list(args['parents'])
                    if role in ('website-editor', 'social-writer') and args['roles'][0] == 'release-researcher':
                        parents.append(ids[0])
                    ids.append(kb.create_task(connection, title=role, body=args['prompt'],
                                              created_by='talk-team', workspace_kind='scratch', project_id='',
                                              parents=parents, max_retries=0,
                                              idempotency_key=args['assignment_id'] + ':' + role))
            output = ids
        elif operation == 'inspect':
            output = []
            for task_id in args['task_ids']:
                task = kb.get_task(connection, task_id)
                if task is None:
                    raise RuntimeError('team_task_missing')
                parents = []
                for parent_id in kb.parent_ids(connection, task_id):
                    parent = kb.get_task(connection, parent_id)
                    if parent is None:
                        raise RuntimeError('team_parent_missing')
                    parents.append({'id': parent.id, 'role': parent.title, 'status': parent.status, 'result': parent.result or ''})
                output.append({'id': task.id, 'role': task.title, 'status': task.status,
                               'prompt': task.body or '', 'result': task.result or '', 'parents': parents})
        elif operation == 'claim':
            task = kb.claim_task(connection, args['task_id'], ttl_seconds=args['timeout'] + 60,
                                 claimer='talk-team:' + args['task_id'])
            run = kb.latest_run(connection, task.id) if task is not None else None
            output = None if run is None else {'run_id': run.id}
        elif operation == 'complete':
            output = kb.complete_task(connection, args['task_id'], result=args['text'], summary=args['text'],
                                      metadata=args['usage'], expected_run_id=args['run_id'], fire_lifecycle_hook=False)
        elif operation == 'fence':
            output = []
            for task_id in args['task_ids']:
                task = kb.get_task(connection, task_id)
                if task and task.status in ('running', 'ready'):
                    run = kb.latest_run(connection, task_id)
                    output.append(kb.block_task(connection, task_id, reason=args['reason'], kind='needs_input',
                                                expected_run_id=run.id if task.status == 'running' and run else None))
        else:
            raise ValueError('invalid_team_kanban_operation')
        json.dump(output, sys.stdout)
    finally:
        connection.close()


if __name__ == '__main__':
    _main()
