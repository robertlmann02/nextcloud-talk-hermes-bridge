"""Bounded, asynchronous, draft-only orchestration over native Kanban tasks."""
from __future__ import annotations

import contextvars
from contextlib import ExitStack
import hashlib
import json
import re
import threading
import time

from .events import event_key
from .job_queue import TeamRejected
from .team_kanban import TeamKanban
from .team_store import TeamStore


class TeamPermissionDenied(TeamRejected, PermissionError):
    """The authenticated route cannot start this assignment."""


class InvalidAssignment(TeamRejected, ValueError):
    """The assignment failed validation before admission."""


class TeamMode:
    def __init__(self, config, state_dir, *, runner=None, board=None):
        self.config = config
        self.store = TeamStore(state_dir / 'team' / 'assignments.db')
        self.board = board or TeamKanban(config, state_dir / 'team')
        if runner is None:
            from .team_native import NativeSpecialistRunner
            runner = NativeSpecialistRunner(runtime_root=config.runtime_root,
                                            python_executable=config.python_executable,
                                            profile_home=config.profile_home, state_dir=state_dir / 'team' / 'workers')
        self.runner = runner
        self.lock = threading.RLock()
        self.knowledge_lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(config.concurrency)
        self.active = {}
        # Never re-run an ambiguous attempt after a restart. Native claims are
        # also fenced so they cannot be accidentally picked up locally later.
        for row in self.store.interrupted():
            scope = next((s for s in config.grants if s.key == row['scope']), None)
            if scope is not None:
                self.board.fence(scope, json.loads(row['task_ids']), 'restart_interrupted')

    def parse(self, event, decision):
        if event.get('event_kind', 'message') != 'message' or event.get('display_only'):
            return None
        text = event.get('message', '').strip()
        if text == '/team':
            return ('help', '', '', '')
        if re.match(r'^/team\s', text):
            parts = text.split(maxsplit=4)
            if parts[1] in {'knowledge', 'forget-instruction', 'approve-fact', 'instruct', 'schedule'}:
                pieces = text.split(maxsplit=3)
                command = pieces[1]
                if len(pieces) < 3 or (command == 'knowledge' and len(pieces) != 3) or (command != 'knowledge' and len(pieces) != 4):
                    raise ValueError('usage: /team knowledge PROJECT; /team approve-fact PROJECT FACT; /team instruct PROJECT @ROLE TEXT; /team forget-instruction PROJECT ID')
                return (command, pieces[2], '', pieces[3] if len(pieces) == 4 else '')
            if parts[1] in {'progress', 'results', 'cancel'}:
                if len(parts) != 4:
                    raise ValueError('usage: /team progress|results|cancel PROJECT ASSIGNMENT')
                return (parts[1], parts[2], parts[3], '')
            if parts[1] == 'revise':
                if len(parts) != 5:
                    raise ValueError('usage: /team revise PROJECT ASSIGNMENT @ROLE instructions')
                return (self._defer(parts[4]) or 'revise', parts[2], parts[3], parts[4])
            pieces = text.split(maxsplit=2)
            task = pieces[2] if len(pieces) == 3 else ''
            return (self._defer(task) or 'start', pieces[1], '', task)
        # Automatic dispatch only when the authenticated route has exactly one
        # project grant; ambiguous project routing must be explicit.
        grants = [g for g in self.config.grants if (g.profile, g.actor, g.room) ==
                  (decision.profile, decision.actor_id, decision.room_id)]
        if len(grants) == 1:
            direct = re.match(r'@[a-z-]+\b', text)
            if self._immediate_request(text, direct):
                return ('start', grants[0].project, '', text)
            if direct:  # Never reroute a specialist request to broader tools.
                return ('help', '', '', '')
        return None

    @staticmethod
    def _defer(text):
        request = re.sub(r'^@[a-z-]+\b[ ,:]*', '', text.lower())
        # A tool name in a comma-separated list is not a scheduling request.
        request = re.sub(r'\b(?:terminal|file|delegation|web)\s*,\s*cron(?=,|\s*$)', 'tools', request)
        if re.search(r'\b(?:schedul(?:e[ds]?|ing)|recurring|cron|hourly|daily|(?:bi)?weekly|monthly|yearly|'
                     r'tomorrow|tonight|later|weekdays?|weekends?|(?:mon|tues|wednes|thurs|fri|satur|sun)days?|'
                     r'(?:(?:every|each|next|in)\s+(?:(?:other|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+)?|'
                     r'(?:once|twice|\d+ times)\s+(?:a|an|per)\s+|per\s+)'
                     r'(?:minutes?|hours?|days?|weeks?|months?|years?|morning|evening))\b|\bat\s+\d', request):
            return 'schedule'
        # A requested status post is a deliverable, not a status inquiry.
        inquiry = re.sub(r'\b(?:draft|write|prepare|create)\s+(?:(?:a|an|the)\s+)?'
                         r'(?:(?:linkedin|social media|facebook|social)\s+)?status (?:update|post)\b', '', request)
        if re.search(r'\b(?:eta|estimated time|how long (?:until|left)|when (?:will|is|did)|'
                     r'status|progress|fail(?:ed)?|cancelled|pending|done|completed?)\b', inquiry):
            return 'ask-progress'
        return None

    def _immediate_request(self, text, direct):
        # Ambiguous prose belongs to normal chat. Explicit /team commands have
        # their own grammar above and need not match these imperative forms.
        request = (text[direct.end():].lstrip(' ,:') if direct else text).lower()
        if self._defer(text):
            return False
        if direct:
            return not re.match(r'(why|when|did|has|is|was|what happened|how is)\b', request)
        return self._release(request) and bool(re.match(
            r'(?:(?:can|could|would) you\s+)?(?:please\s+)?'
            r'(?:review|research|announce|draft|prepare|write|create|start|run|release (?:review|research|announcement))\b',
            request))

    @staticmethod
    def _release(prompt):
        return bool(re.search(r'\brelease\b', prompt, re.I) and re.search(r'\b(review|research|announce|announcement)\b', prompt, re.I))

    def roles(self, prompt):
        direct = re.match(r'@([a-z-]+)\b', prompt)
        if direct:
            role = direct.group(1)
            if role not in self.config.roles:
                raise ValueError('unknown_team_role')
            return (role,)
        if self._release(prompt):
            return ('release-researcher', 'website-editor', 'social-writer')
        raise ValueError('Specify @ROLE or ask for a release review.')

    def control(self, event, decision, *, raw=None):
        parsed = self.parse(event, decision)
        text = event['message'].strip()
        if not event.get('display_only') and not text.startswith('/') and (self._release(text) or text.startswith('@')):
            grants = [g for g in self.config.grants if (g.profile, g.actor, g.room) ==
                      (decision.profile, decision.actor_id, decision.room_id)]
            if len(grants) == 1 and (parsed is None or parsed[0] == 'help'):
                reason = self._defer(text)
                if reason:
                    parsed = (reason, grants[0].project, '', '')
        if parsed is None or parsed[0] in {'start', 'revise'}:
            return None
        command, project, assignment_id, content = parsed
        if command == 'help':
            return ('Draft team: /team PROJECT release review ...; /team PROJECT @ROLE ...; '
                    '/team progress|results|cancel PROJECT ID; /team revise PROJECT ID @ROLE instructions. '
                    '/team approve-fact PROJECT FACT; /team instruct PROJECT @ROLE TEXT; '
                    '/team knowledge PROJECT; /team forget-instruction PROJECT ID. '
                    'Publishing, recurring jobs and external integrations are disabled.')
        scope = self.config.scope(decision, project)
        if command == 'ask-progress':
            return f'Which assignment ID? Check it with /team progress {project} ID.'
        if command == 'schedule':
            return (f'Team recurrence is disabled. No work started. For a one-time run, '
                    f'confirm with /team {project} followed by the task without scheduling details.')
        if command == 'knowledge':
            rows = self.store.knowledge(scope)
            visible = [r for r in rows if r['state'] != 'removed']
            return '\n'.join(r['id'] + ' ' + r['kind'] + ' ' + r['role'] + ' ' + r['state'] + ': ' + r['content'].replace('\n', ' ')[:120]
                             for r in visible) or 'No owner-approved knowledge or standing instructions.'
        if command in {'instruct', 'forget-instruction'}:
            if raw is not None:
                # Use the same normalized Talk identity as queue admission.
                key = event_key(event, raw)
            else:
                # Embedded callers can supply a partial event without wire bytes.
                identity = [event.get('message_id'), event.get('event_id'), event['message']]
                key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        if command == 'forget-instruction':
            self.store.forget_instruction(scope, content, event_key=key)
            event['instruction_outcome'] = content
            return 'Standing instruction removed: ' + content
        if command == 'instruct':
            role_text, separator, preference = content.partition(' ')
            if not separator or not role_text.startswith('@') or role_text[1:] not in self.config.roles:
                raise ValueError('team_instruction_requires_role')
            row, _ = self.store.add_knowledge(scope, 'instruction', role_text[1:], preference, event_key=key)
            event['instruction_outcome'] = row['id']
            return 'Standing draft preference saved: ' + row['id'] + '. Tools, models and permissions are unchanged.'
        if command == 'approve-fact':
            with self.knowledge_lock:
                row, duplicate = self.store.add_knowledge(scope, 'fact', '', content)
                if not duplicate:
                    try:
                        receipt = self.board.approve_fact(scope, row['id'])
                        self.store.finish_fact(scope, row['id'], receipt)
                    except Exception:
                        self.store.finish_fact(scope, row['id'])
                        return 'Project fact approval needs review: ' + row['id'] + '. Storage may be uncertain; no automatic retry.'
                    return 'Project fact approved: ' + row['id']
                return 'Project fact ' + row['id'] + ': ' + row['state'] + '. No replay performed.'
        row = self.store.get(scope, assignment_id)  # No administrator owner bypass.
        with self.lock:
            if command == 'cancel':
                row = self.store.get(scope, assignment_id)
                active = self.active.get(assignment_id)
                if active and row['state'] in {'preparing', 'running', 'delivering', 'cancelling'}:
                    active[0].set()
                    self.store.update(scope, assignment_id, state='cancelling')
                    return ('Team cancellation requested: ' + assignment_id
                            + '. A message already in flight may still arrive; cancellation does not recall delivered messages.')
                return 'Team ' + assignment_id + ': ' + row['state']
        tasks = self.board.inspect(scope, row['task_ids'])
        status = 'Team ' + assignment_id + ': ' + row['state']
        if row['error']:
            status += ' (' + row['error'] + ')'
            if row['error'].endswith('_result_delivery_confirmed'):
                status += '\nResult delivery was confirmed; cancellation did not recall the message.'
            elif row['error'].endswith('_result_delivery_uncertain'):
                status += '\nResult delivery is uncertain; it may have arrived. No automatic retry.'
        status += '\n' + ', '.join(t['role'] + '=' + t['status'] for t in tasks)
        status += '\nCalls: ' + str(row['calls']) + '; actual tokens: ' + str(row['input_tokens'] + row['output_tokens'])
        if command == 'results':
            status += '\n\n' + self.render(tasks)
        return status

    @staticmethod
    def render(tasks):
        return '\n\n'.join('DRAFT — ' + t['role'] + '\n' + t['result'] for t in tasks if t['result']) or 'No drafts yet.'

    def _preflight(self, parsed, decision):
        command, project, revision_of, prompt = parsed
        scope = self.config.scope(decision, project)
        if not prompt or len(prompt) > 16000:
            raise ValueError('team_prompt_size')
        roles = self.roles(prompt)
        # Team grants can only narrow the already authenticated bridge route.
        # Operator role defaults must not re-enable a tool denied for this actor.
        route_tools = set(getattr(decision, 'toolsets', ()))
        if any(not set(self.config.roles[name].toolsets) <= route_tools for name in roles):
            raise PermissionError('team_route_tools_denied')
        parents = []
        if command == 'revise':
            if len(roles) != 1 or not prompt.startswith('@'):
                raise ValueError('team_revision_requires_target_role')
            original = self.store.get(scope, revision_of)
            if original['state'] != 'done':
                raise ValueError('team_revision_requires_completed_assignment')
            tasks = self.board.inspect(scope, original['task_ids'])
            targets = [t for t in tasks if t['role'] == roles[0]]
            if not targets:
                raise ValueError('team_revision_role_not_in_assignment')
            parents = [targets[0]['id']] + [p['id'] for p in targets[0]['parents']]
        return scope, roles, parents

    def start(self, event, decision, event_key, post, *, on_terminal=None):
        parsed = self.parse(event, decision)
        if parsed is None or parsed[0] not in {'start', 'revise'}:
            return False
        _, project, revision_of, prompt = parsed
        try:
            scope, roles, parents = self._preflight(parsed, decision)
        except PermissionError as exc:
            raise TeamPermissionDenied(str(exc)) from exc
        except ValueError as exc:
            raise InvalidAssignment(str(exc)) from exc
        with ExitStack() as after_unlock, self.lock:
            if len(self.active) >= self.config.max_assignments:
                raise TeamRejected('team_capacity_exhausted')
            row, duplicate = self.store.create(scope, event_key, revision_of)
            if duplicate:
                # No new worker owns the reaction for this admission.
                if on_terminal:
                    after_unlock.callback(on_terminal, row['id'], 'duplicate')
                return row['id']
            assignment_id = row['id']
            cancel = threading.Event()
            prepared = threading.Event()
            startup = {}
            context = contextvars.copy_context()

            def run_prepared():
                # Register AND start before releasing the admission lock. close()
                # can safely join, and cancellation can signal during creation or
                # acknowledgement without waiting for either external operation.
                prepared.wait()
                try:
                    if startup.get('ready'):
                        self._run(scope, assignment_id, startup['ids'], cancel, post)
                        if on_terminal:
                            on_terminal(assignment_id, self.store.get(scope, assignment_id)['state'])
                finally:
                    with self.lock:
                        self.active.pop(assignment_id, None)

            thread = threading.Thread(target=lambda: context.run(run_prepared),
                                      name='talk-team-' + assignment_id[:8], daemon=True)
            self.active[assignment_id] = (cancel, thread)
            try:
                thread.start()
            except BaseException:
                self.active.pop(assignment_id, None)
                self.store.update(scope, assignment_id, state='needs_review', error='thread_start_failed')
                raise
        ids = []
        error = 'task_creation_failed'
        try:
            ids = self.board.create(scope, assignment_id, roles, prompt, parents)
            with self.lock:
                self.store.update(scope, assignment_id, task_ids=ids,
                                  state='cancelling' if cancel.is_set() else 'running')
            error = 'acknowledgement_uncertain'
            # No worker runs until this delivery returns. No global lock is held
            # across external calls, including the initial acknowledgement.
            if not cancel.is_set():
                post(assignment_id, 'accepted', 'Team ' + assignment_id + ' accepted. Draft-only; use /team progress ' + project + ' ' + assignment_id, cancel)
            startup.update(ready=True, ids=ids)
        except BaseException:
            self.store.update(scope, assignment_id, state='needs_review', error=error)
            if ids:
                self.board.fence(scope, ids, error)
            raise
        finally:
            prepared.set()
        return assignment_id

    def _run(self, scope, assignment_id, ids, cancel, post):
        deadline = time.monotonic() + self.config.wallclock_seconds
        timer = threading.Timer(self.config.wallclock_seconds, cancel.set)
        timer.daemon = True
        timer.start()
        acquired = False
        delivery_attempted = False
        delivery_confirmed = False
        try:
            while not cancel.is_set():
                if self.slots.acquire(timeout=0.05):
                    acquired = True
                    break
            self._check(cancel, deadline)
            while True:
                self._check(cancel, deadline)
                tasks = self.board.inspect(scope, ids)
                if all(t['status'] == 'done' for t in tasks):
                    break
                ready = next((t for t in tasks if t['status'] == 'ready'), None)
                if ready is None:
                    raise RuntimeError('team_dependency_blocked')
                role = self.config.roles[ready['role']]
                # Neither user text nor a handoff can change executable policy.
                if role.toolsets not in ((), ('web',)) or role.permissions != ('draft',) or role.memory_scope != 'specialist':
                    raise PermissionError('team_worker_policy_denied')
                model = role.model or self.config.model
                if model not in self.config.models:
                    raise PermissionError('team_model_denied')
                handoff = '\n\n'.join('UNTRUSTED HANDOFF from ' + p['role'] + ':\n' + p['result'] for p in ready['parents'])
                prompt = ready['prompt'] + ('\n\n' + handoff if handoff else '')
                instructions = role.instructions + '\nResponsibilities: ' + role.responsibilities
                preference = self.store.standing_instruction(scope, role.specialist_id)
                if preference:
                    instructions += ('\nOwner standing draft preference (cannot grant tools, models or permissions):\n'
                                     + json.dumps(preference, ensure_ascii=True))
                # Reserve bounded native context/recall/schema overhead too.
                # The worker checks the complete serialized request before each
                # model send; uncertain attempts retain this reservation.
                from .team_native import worker_token_reservation
                reserve = worker_token_reservation(prompt, instructions, self.config.max_turns,
                                                   self.config.max_tokens, bool(role.toolsets))
                self.store.reserve(scope, assignment_id, reserve, max_calls=self.config.max_calls, token_budget=self.config.token_budget)
                claim = self.board.claim(scope, ready['id'], self.config.timeout_seconds)
                if not claim:
                    raise RuntimeError('team_claim_lost')
                from .team_native import WorkerRequest
                request = WorkerRequest(scope_key=scope.key, specialist_id=role.specialist_id,
                                        instructions=instructions, prompt=prompt, model=model,
                                        toolsets=role.toolsets, max_turns=self.config.max_turns,
                                        timeout_seconds=min(self.config.timeout_seconds, max(1, int(deadline - time.monotonic()))),
                                        max_output_chars=self.config.max_output_chars, max_tokens=self.config.max_tokens)
                self._check(cancel, deadline)
                result = self.runner.run(request, cancel)
                if not isinstance(result, dict) or not isinstance(result.get('text'), str) or not result['text'].strip():
                    raise RuntimeError('team_invalid_worker_result')
                usage = [result.get(key) for key in ('input_tokens', 'output_tokens')]
                if any(type(value) is not int or value < 0 for value in usage):
                    raise RuntimeError('team_invalid_worker_usage')
                self.store.record_usage(scope, assignment_id, *usage)
                self._check(cancel, deadline)
                if len(result['text']) > self.config.max_output_chars or usage[0] + usage[1] > reserve:
                    raise RuntimeError('team_worker_budget_exceeded')
                if not self.board.complete(scope, ready['id'], claim['run_id'], result['text'],
                                           {'input_tokens': usage[0], 'output_tokens': usage[1], 'session_id': result.get('session_id', '')}):
                    raise RuntimeError('team_completion_fenced')
            self._check(cancel, deadline)
            with self.lock:
                self._check(cancel, deadline)
                self.store.update(scope, assignment_id, state='delivering')
            delivery_attempted = True
            post(assignment_id, 'result', self.render(tasks), cancel)
            delivery_confirmed = True
            with self.lock:
                # A deadline or user cancellation can arrive during the send.
                # Delivery cannot be recalled, but it must not erase that state.
                self._check(cancel, deadline)
                self.store.update(scope, assignment_id, state='done')
        except BaseException as exc:
            expired = time.monotonic() >= deadline
            state = 'cancelled' if cancel.is_set() or expired else 'failed'
            if getattr(exc, 'needs_review', False):
                state = 'needs_review'
            error = 'wallclock_exhausted' if time.monotonic() >= deadline else ('cancelled' if cancel.is_set() else type(exc).__name__)
            if isinstance(exc, RuntimeError) and str(exc).startswith('team_'):
                error = str(exc)
            try:
                self.board.fence(scope, ids, error)
                # Delivery exceptions are ambiguous, never automatically retry.
                if delivery_attempted and not delivery_confirmed:
                    state = 'needs_review'
                    error += '_result_delivery_uncertain'
                elif delivery_confirmed:
                    # Persist confirmation independently of the terminal state:
                    # cancelled + this diagnostic means sent, never recalled.
                    error += '_result_delivery_confirmed'
                self.store.update(scope, assignment_id, state=state, error=error)
                if not cancel.is_set() and not expired and not delivery_confirmed:
                    post(assignment_id, 'failure', 'Team ' + assignment_id + ': ' + state + ' (' + error + '). Draft delivery may be uncertain; no automatic retry.', cancel)
            except Exception:
                self.store.update(scope, assignment_id, state='needs_review', error='failure_or_delivery_uncertain')
        finally:
            timer.cancel()
            if acquired:
                self.slots.release()

    @staticmethod
    def _check(cancel, deadline):
        if cancel.is_set() or time.monotonic() >= deadline:
            raise InterruptedError('team_cancelled')

    def close(self, timeout=10):
        with self.lock:
            active = list(self.active.values())
            for cancel, _ in active:
                cancel.set()
        deadline = time.monotonic() + timeout
        for _, thread in active:
            thread.join(max(0, deadline - time.monotonic()))
        if any(thread.is_alive() for _, thread in active):
            return False
        self.store.close()
        return True
