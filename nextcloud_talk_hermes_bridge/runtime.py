"""Bridge integration coordinator: authenticated admission, durable work and scope.

Nothing starts on import. A runtime owns one queue and one process lock; no
external Hermes/provider database is migrated. Handler/client adapters are
injected so transport tests do not need a model or a production account.
"""
from __future__ import annotations

import contextvars
from dataclasses import dataclass
import fcntl
import hashlib
import json
from inspect import getattr_static
import os
from pathlib import Path
import threading
import time
import uuid
from typing import Protocol

from .artifacts import ArtifactError, ArtifactPublisher, Grant, Scope
from .approvals import ApprovalManager, safe_display
from .config import BridgeSettings
from .events import event_key, stable_actor, validate_event
from .job_queue import SQLiteJobQueue, create_worker_pool, RequiredMemoryUnavailable, TeamRejected
from .permissions import PermissionDecision, PermissionPolicy
from .security import SecurityError
from .talk_client import TALK_MESSAGE_LIMIT


@dataclass(frozen=True)
class ExecutionContext:
    runtime: "BridgeRuntime"
    job_id: str
    decision: PermissionDecision
    cancellation: "Cancellation"
    delivery_id: str = ""


class Cancellation(Protocol):
    def is_set(self) -> bool: ...


_CURRENT: contextvars.ContextVar[ExecutionContext | None] = contextvars.ContextVar("bridge_execution", default=None)


def current_execution() -> ExecutionContext | None:
    return _CURRENT.get()


class ExecutionUncertain(RuntimeError):
    """The action or external receipt cannot safely be repeated automatically."""


def send_parts(message, key, send, *, ledger=None, job_id=None, reference_id=''):
    """Send serially under an already reserved logical ID, stopping on uncertainty.

    The root binds the entire text and options, including the unsent suffix.
    Child keys live outside caller-controlled ID namespaces. No continuation
    from an existing reservation, even if an earlier part was confirmed.
    """
    if not message:
        raise ValueError('empty_delivery')
    multipart = len(message) > TALK_MESSAGE_LIMIT
    root = hashlib.sha256(key.encode()).hexdigest()
    for index, start in enumerate(range(0, len(message), TALK_MESSAGE_LIMIT), 1):
        part = message[start:start + TALK_MESSAGE_LIMIT]
        child = f'part:{root}:{index}'
        reference = hashlib.sha256(child.encode()).hexdigest() if multipart else reference_id
        if multipart and ledger is not None:
            reservation = ledger.reserve_delivery(child, {'message': part, 'reference_id': reference}, job_id=job_id)
            if not reservation['created']:
                raise ExecutionUncertain('part_already_reserved')
        try:
            result = send(part, reference)
            if (not isinstance(result, dict) or result.get('ok') is not True
                    or result.get('unconfirmed')
                    or ('post_status' in result and result['post_status'] not in (200, 201))):
                raise ExecutionUncertain('post_unconfirmed')
            if multipart and ledger is not None:
                ledger.mark_delivery_sent(child, remote_id=result.get('message_id'))
        except Exception:
            if multipart and ledger is not None:
                ledger.mark_delivery_ambiguous(child)
            raise
    return result


class _ArtifactLedger:
    """Bind the publisher's ledger contract to the actual durable job queue."""
    def __init__(self, queue):
        self.queue = queue
        self.reservation = None

    def reserve(self, scope, key, digest):
        identity = [scope.actor_id, scope.room_id, scope.owner_id, key]
        self.key = 'artifact:' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        result = self.queue.reserve_delivery(
            self.key, {'scope': scope.__dict__, 'digest': digest}, job_id=scope.job_id)
        self.reservation = (scope, key, digest)
        return 'new' if result['created'] else result['state']

    def _check(self, scope, key, digest):
        if self.reservation != (scope, key, digest):
            raise ArtifactError('ledger_scope_denied')

    def pending(self, scope, key, digest):
        self._check(scope, key, digest)  # reserve already durably wrote pending

    def sent(self, scope, key, digest):
        self._check(scope, key, digest)
        self.queue.mark_delivery_sent(self.key)

    def ambiguous(self, scope, key, digest):
        self._check(scope, key, digest)
        self.queue.mark_delivery_ambiguous(self.key)


class _LazyArtifactClient:
    """Instantiate credentials/transport only AFTER the durable reservation.

    Factory must return a locally constructed, scope-pinned PrivateClient. No
    transport call (including factory invocation) occurs during prepare().
    """
    def __init__(self, scope, factory, cancellation):
        self.scope, self.factory, self.cancellation = scope, factory, cancellation
        self.client = None

    def _get(self):
        if self.cancellation.is_set():
            raise ArtifactError('delivery_cancelled')
        if self.client is None:
            self.client = self.factory(self.scope)
            if self.client.scope != self.scope:
                raise ArtifactError('client_scope_denied')
        return self.client

    def put_private(self, name, data, mime):
        return self._get().put_private(name, data, mime)

    def read_private(self, name, max_bytes):
        return self._get().read_private(name, max_bytes)

    def post(self, message, **fields):
        return self._get().post(message, **fields)


class BridgeRuntime:
    def __init__(self, adapter, *, env=None, start_workers=True,
                 artifact_grants=(), artifact_client_factory=None, team_runner=None, team_board=None):
        # Only trusted operator construction may opt in: no incoming event,
        # display actor, HTTP options, or model prose can supply grants/owners.
        self.artifact_grants = tuple(artifact_grants)
        if any(not isinstance(grant, Grant) for grant in self.artifact_grants):
            raise ArtifactError('grants_invalid')
        if self.artifact_grants and not callable(artifact_client_factory):
            raise ArtifactError('client_factory_required')
        self.artifact_client_factory = artifact_client_factory
        self.adapter = adapter
        self.env = dict(os.environ if env is None else env)
        self.settings = BridgeSettings.from_env(self.env)
        policy_env = dict(self.env)
        policy_env.setdefault("HERMES_PROFILE", getattr(adapter, "HERMES_PROFILE", "default"))
        policy_env.setdefault("HERMES_TOOLSETS", self.settings.toolsets)
        self.policy = PermissionPolicy.from_env(policy_env)
        admins = {x.strip() for x in self.env.get("TALK_APPROVAL_ADMINS", "").split(",") if x.strip()}
        admins.update(x.strip() for x in self.env.get("TALK_APPROVAL_ADMIN_ACTORS", "").split(",") if x.strip())
        admins.update(self.policy.admins)
        self.approvals = ApprovalManager(admin_actor_ids=admins)
        self._queue: SQLiteJobQueue | None = None
        self.pool = None
        self._owner_fd = None
        self._closed = False
        self.team = None
        parent = self.settings.queue_db.parent
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lock_path = self.settings.queue_db.with_suffix(".runtime.lock")
        try:
            self._owner_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            info = os.fstat(self._owner_fd)
            if info.st_uid != os.getuid() or info.st_nlink != 1:
                raise PermissionError("unsafe_runtime_lock")
            os.fchmod(self._owner_fd, 0o600)
            fcntl.flock(self._owner_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._queue = SQLiteJobQueue(
                self.settings.queue_db, max_pending=self.settings.max_pending_jobs,
                max_running=self.settings.max_concurrent_jobs,
                max_payload_bytes=self.settings.max_request_bytes * 2,
                # Generated replies have an independent configured output bound.
                # Allow worst-case JSON escaping plus routing/options overhead
                # without weakening the inbound queue payload admission bound.
                max_delivery_bytes=max(self.settings.max_request_bytes * 2,
                                       self.settings.output_max_chars * 6 + 65536),
            )
            # The exclusive instance lock proves the old bridge owner is gone.
            # Recovery terminates old running records; it never reruns tool work.
            self.queue.recover_interrupted()
            from .team_config import TeamConfig
            team_config = TeamConfig.from_env(self.env)
            if team_config.enabled:
                from .team_mode import TeamMode
                self.team = TeamMode(team_config, self.settings.state_dir, runner=team_runner, board=team_board)
            if start_workers:
                self.pool = create_worker_pool(
                    self.queue, self._execute,
                    workers=min(self.settings.workers, self.settings.max_concurrent_jobs))
        except BaseException:
            if self._queue is not None:
                self._queue.close()
            if self._owner_fd is not None:
                os.close(self._owner_fd)
                self._owner_fd = None
            raise

    @property
    def queue(self) -> SQLiteJobQueue:
        if self._queue is None:
            raise RuntimeError("queue_not_initialized")
        return self._queue

    def accept(self, event: dict, raw: bytes, *, source_payload=None, strict_payload=False) -> dict:
        room, actor = validate_event(event)
        decision = self.policy.evaluate(event)
        if not decision.allowed:
            raise PermissionError("event_not_authorized")
        resolve_callback = getattr(self.adapter, 'resolve_callback', None)
        if callable(resolve_callback) and resolve_callback(event, self) is True:
            return {"accepted": True, "control": True}
        raw_actor = event.get("actor_id", "")
        control_actor = raw_actor if raw_actor in self.approvals.admin_actor_ids else actor
        normalized = dict(event)
        if normalized.get("event_kind", "message") == "message" and normalized.get("message_id"):
            normalized["event_id"] = "message:" + str(normalized["message_id"])
        # Control responses must not sit behind the very job awaiting approval.
        if event.get("event_kind", "message") == "message" and not event.get('display_only'):
            control_text = event.get("message", "")
            parser = getattr(self.adapter, "_extract_slash_command", None)
            parsed = parser(control_text) if callable(parser) else None
            if isinstance(parsed, tuple) and len(parsed) == 2 and parsed[0] in {"approve", "deny", "stop"}:
                control_text = "/" + ("deny" if parsed[0] == "stop" else parsed[0]) + (" " + parsed[1] if parsed[1] else "")
            if self.approvals.resolve_text(room, control_actor, control_text):
                return {"accepted": True, "control": True}
            if self.team is not None:
                from .team_store import InstructionReplay
                control_event = dict(normalized)
                control_event.pop('instruction_outcome', None)
                try:
                    team_control = self.team.control(control_event, decision, raw=raw)
                except InstructionReplay as replay:
                    return {'accepted': True, 'control': True, 'duplicate': True, 'outcome': replay.args[0]}
                except (PermissionError, ValueError, RuntimeError):
                    team_control = "Team request denied or invalid; check the project, assignment and operator grant."
                if team_control is not None:
                    if team_control:
                        self.adapter.post(room, team_control, event.get("message_id", 0))
                    if 'instruction_outcome' in control_event:
                        return {'accepted': True, 'control': True, 'duplicate': False,
                                'outcome': control_event['instruction_outcome']}
                    return {"accepted": True, "control": True}
            control = self._job_command(event, decision)
            if control is not None:
                self.adapter.post(room, control, event.get("message_id", 0))
                return {"accepted": True, "control": True}
        elif event.get("event_kind") == "reaction_added":
            if self.approvals.resolve_reaction(
                room, control_actor, str(event.get("reaction_message_id", "")), event.get("reaction", "")
            ):
                return {"accepted": True, "control": True}
        key = event_key(normalized, raw)
        scope = self.env.get("TALK_INSTANCE_ID") or getattr(self.adapter, "APP_ID", "hermes_talk_bridge")
        key = hashlib.sha256(json.dumps([scope, key], separators=(",", ":")).encode()).hexdigest()
        receipt = self.queue.enqueue(
            {"event": normalized, "source_payload": source_payload}, key, room, actor,
            idempotent=False, max_attempts=1,
            **({'strict_payload': True} if strict_payload else {}),
        )
        if receipt is None:
            raise ExecutionUncertain("queue_receipt_missing")
        return {"accepted": True, "job_id": receipt["id"], "duplicate": receipt["duplicate"],
                "state": receipt["state"]}

    def _job_command(self, event, decision):
        text = event.get("message", "").strip()
        command, _, argument = text.partition(" ")
        if command not in {"/jobs", "/job", "/cancel"}:
            return None
        if command == "/jobs":
            rows = self.queue.list(room_id=decision.room_id, newest=True, limit=20,
                                   actor_id=None if decision.is_admin else decision.actor_id)
            return "Jobs: " + (", ".join(row["id"] + "=" + row["state"] for row in rows) or "none")
        job_id = argument.strip()
        job = self.queue.get(job_id) if job_id else None
        if (not job or job.get("room_id") != decision.room_id
                or (job.get("actor_id") != decision.actor_id and not decision.is_admin)):
            return "Job not found or not authorized."
        if command == "/cancel":
            self.queue.cancel(job_id, room_id=decision.room_id,
                              actor_id=None if decision.is_admin else decision.actor_id)
            return "Cancellation requested for " + job_id + ". Check /job " + job_id + " for confirmation."
        suffix = " (operator review required)" if job.get("needs_review") else ""
        result = job.get('result')
        if isinstance(result, dict) and result.get('team') and result.get('assignment_id'):
            suffix += ' (team admission; assignment ' + result['assignment_id'] + ')'
        return "Job " + job_id + ": " + job["state"] + suffix

    def _execute(self, job, cancellation):
        event = job["payload"]["event"]
        decision = self.policy.evaluate(event)
        if not decision.allowed:
            raise PermissionError("queued_permission_revoked")
        raw_payload = job["payload"].get("source_payload")
        if raw_payload is not None:
            enriched = self.adapter.extract(raw_payload)
            if not enriched or validate_event(enriched) != validate_event(event):
                raise SecurityError("event_identity_changed")
            event = enriched
        token = _CURRENT.set(ExecutionContext(self, job["id"], decision, cancellation))
        reaction = getattr(self.adapter, 'react', None)
        progress_enabled = self.env.get('TALK_PROCESSING_REACTIONS', '0').lower() in {'1', 'true', 'yes', 'on'}
        message_id = event.get('message_id')
        progress_enabled = (progress_enabled and callable(reaction) and type(message_id) is int
                            and message_id > 0 and event.get('event_kind', 'message') == 'message')
        acknowledged = False
        completed = False
        detached = False

        def finish_team(assignment_id, state):
            # The admission job can already be settled; its cancellation token
            # is no longer meaningful. Trust the specialist and its own receipt.
            try:
                if not callable(reaction) or self.policy.evaluate(event) != decision:
                    return
                reaction(decision.room_id, message_id, '👀', remove=True)
                if state == 'done':
                    receipt = self.queue.get_delivery('reply:team:' + assignment_id + ':result')
                    if receipt and receipt['state'] == 'sent':
                        reaction(decision.room_id, message_id, '✅')
                elif state in {'failed', 'needs_review'}:
                    reaction(decision.room_id, message_id, '❌')
            except Exception:  # Decorative failures must never replay a specialist.
                pass

        try:
            if progress_enabled and not cancellation.is_set():
                try:
                    acknowledged = reaction(decision.room_id, message_id, '👀') is True
                except Exception:  # noqa: BLE001 - decorative UI must not block task execution.
                    pass
            if self.team is not None:
                try:
                    started = self.team.start(event, decision, job["id"], self._team_post(event, decision),
                                              on_terminal=finish_team if acknowledged else None)
                except TeamRejected:
                    try:
                        self.adapter.post(decision.room_id, "Team request denied; check the project, role and permissions.", message_id)
                    except Exception:
                        pass  # A failed notice cannot change a pre-execution rejection.
                    raise
                if started:
                    detached = True
                    return {"ok": True, "team": True, "assignment_id": started}
            try:
                self.adapter.handle(event)
            except RequiredMemoryUnavailable:
                try:
                    self.adapter.post(decision.room_id, 'Required memory unavailable. Request not started.', message_id)
                except Exception:
                    pass  # A failed notice cannot turn a preflight error into uncertain execution.
                raise
            completed = True
            return {"ok": True}
        finally:
            if acknowledged and not detached:
                try:
                    reaction(decision.room_id, message_id, '👀', remove=True)
                    if not cancellation.is_set():
                        reaction(decision.room_id, message_id, '✅' if completed else '❌')
                except Exception:  # noqa: BLE001 - never retry or replace a task result for reactions.
                    pass
            self.approvals.cancel_run(job["id"])
            _CURRENT.reset(token)

    def _team_post(self, event, decision):
        parent = current_execution()
        if parent is None or parent.runtime is not self:
            raise PermissionError("team_admitted_execution_required")
        def publish(assignment_id, phase, message, cancellation):
            # Re-authorize the pinned caller before every asynchronous send.
            fresh = self.policy.evaluate(event)
            if not fresh.allowed or fresh != decision or cancellation.is_set():
                raise PermissionError("team_delivery_denied_or_cancelled")
            execution = ExecutionContext(self, parent.job_id, decision, cancellation,
                                         delivery_id="team:" + assignment_id + ":" + phase)
            token = _CURRENT.set(execution)
            try:
                final = getattr(self.adapter, "_post_final", None)
                if not callable(final):
                    raise RuntimeError("team_receipt_adapter_required")
                status = final(decision.room_id, message, event.get("message_id", 0))
                if status not in {200, 201}:
                    raise ExecutionUncertain("team_delivery_unconfirmed")
            finally:
                _CURRENT.reset(token)
        return publish

    def request_approval(self, request, execution: ExecutionContext):
        displayed = self.adapter._redact_approval_text(request.prompt)
        if safe_display(displayed) is None:
            return "d"
        operator_choices = ("once",)
        persistent = self.env.get("TALK_ALLOW_PERSISTENT_APPROVALS", "1" if self.policy.legacy else "0")
        if persistent.lower() in {"1", "true", "yes", "on"}:
            operator_choices = ("once", "session", "always")
        native_choices = ["once"]
        if getattr(request, "allow_session", False):
            native_choices.append("session")
        if request.allow_permanent:
            native_choices.append("always")
        pending = self.approvals.create(
            execution.decision.room_id, execution.decision.actor_id, execution.job_id,
            hashlib.sha256(request.prompt.encode()).hexdigest(), displayed,
            timeout=min(self.settings.approval_timeout, 300), allowed_decisions=operator_choices,
            native_advertised_decisions=native_choices,
        )
        result = {}
        card = ("Protected action approval " + pending.request_id + ":\n" + displayed
                + "\nReply /approve " + pending.request_id + " once or /deny " + pending.request_id)
        if "session" in pending.allowed_decisions:
            card += "\nOptional explicit choice: /approve " + pending.request_id + " session"
        if "always" in pending.allowed_decisions:
            card += "\nOptional explicit choice: /approve " + pending.request_id + " always"
        try:
            status = self.adapter.post(execution.decision.room_id, card, _message_result=result)
        except Exception:
            status = None
        if status not in {200, 201} or result.get('unconfirmed'):
            self.approvals.cancel_run(execution.job_id)
            return "d"
        if result.get("message_id"):
            self.approvals.bind_prompt(pending.request_id, str(result["message_id"]))
        while not pending.event.wait(0.05):
            if request.cancel_event.is_set() or execution.cancellation.is_set():
                self.approvals.cancel_run(execution.job_id)
                return "d"
            if time.monotonic() >= pending.expires_at:
                break
        answer = self.approvals.wait(pending)
        return {"once": "o", "session": "s", "always": "a"}.get(answer, "d") if isinstance(answer, str) else "d"

    def handles_artifacts(self, message):
        """Bridge _post_final may use this to opt into the artifact reply lane."""
        return bool(self.artifact_grants) and isinstance(message, str) and any(
            line.lstrip().startswith('MEDIA:') for line in message.splitlines())

    def _deliver_artifacts(self, token, message, delivery_id, options):
        execution = current_execution()
        if (execution is None or execution.runtime is not self or
                not execution.decision.allowed or execution.decision.room_id != token):
            return {'ok': False, 'error': 'artifact_scope_required'}
        if execution.cancellation.is_set():
            return {'ok': False, 'error': 'delivery_cancelled'}
        decision = execution.decision
        grants = tuple(g for g in self.artifact_grants
                       if (g.actor_id, g.room_id) == (decision.actor_id, decision.room_id))
        owners = {g.owner_id for g in grants}
        if len(owners) != 1:
            return {'ok': False, 'error': 'artifact_owner_route_denied'}
        # A confirmed post must retain the existing outbound context/memory path.
        # This hook records only; it MUST NOT send/upload or call deliver again.
        record = getattr(self.adapter, 'record_delivery', None)
        if not callable(record):
            return {'ok': False, 'error': 'artifact_context_hook_required'}
        scope = Scope(decision.actor_id, decision.room_id, next(iter(owners)), execution.job_id)
        options = dict(options)
        actor = options.pop('actor', 'Proactive delivery')
        if not isinstance(actor, str):
            return {'ok': False, 'error': 'artifact_actor_invalid'}
        client = _LazyArtifactClient(scope, self.artifact_client_factory, execution.cancellation)
        publisher = ArtifactPublisher(grants, client, _ArtifactLedger(self.queue))
        stable_id = delivery_id or options.get('reference_id') or execution.job_id
        try:
            result = publisher.publish(message, scope, stable_id, **options)
        except ArtifactError as exc:
            return {'ok': False, 'error': str(exc)}
        except Exception:
            return {'ok': False, 'error': 'artifact_delivery_uncertain'}
        response = {'ok': True, 'status': 'sent', 'duplicate': result['duplicate'],
                    'room_token': token, 'files': result.get('files', ())}
        if not result['duplicate']:
            response['message_id'] = result['receipt']['message_id']
            try:
                record(token, result['message'], actor=actor)
                response['context_synced'] = True
            except Exception:
                # A local memory failure cannot undo the remote receipt or permit
                # reupload/repost. Keep sent durable and expose degraded sync.
                response['context_synced'] = False
        return response

    def deliver(self, token, message, *, delivery_id="", **kwargs):
        if not isinstance(token, str) or not isinstance(message, str):
            return {"ok": False, "error": "invalid delivery"}
        if not token.strip():
            return {"ok": False, "error": "missing room_token"}
        if not message.strip():
            return {"ok": False, "error": "missing message"}
        if len(token) > 512 or len(message) > max(65536, self.settings.output_max_chars):
            return {"ok": False, "error": "delivery size limit"}
        if token in self.policy.denied_rooms or (self.policy.rooms and token not in self.policy.rooms):
            return {"ok": False, "error": "room not authorized"}
        if self.handles_artifacts(message):
            return self._deliver_artifacts(token, message, delivery_id, kwargs)
        # Existing clients without an ID still work. Cross-request idempotency
        # requires a stable caller-supplied delivery_id/referenceId, not a text hash.
        stable_id = delivery_id or kwargs.get("reference_id") or uuid.uuid4().hex
        descriptor = {"room": token, "message": message, "options": kwargs}
        key = "outbound:" + str(stable_id)
        reservation = self.queue.reserve_delivery(key, descriptor)
        if not reservation["created"]:
            existing = self.queue.get_delivery(key)
            if existing is None:
                raise ExecutionUncertain("delivery_receipt_missing")
            state = existing["state"]
            return {"ok": state == "sent", "status": state, "duplicate": True}
        try:
            separate_context = False
            if len(message) > TALK_MESSAGE_LIMIT:
                # The built-in adapter records one logical turn only after all
                # parts succeed. Other adapters can use their normal sender.
                separate_context = getattr_static(self.adapter, 'deliver_part', None) is not None
                sender = self.adapter.deliver_part if separate_context else self.adapter.deliver

                def send(part, reference):
                    return sender(token, part, **dict(kwargs, reference_id=reference))
                result = send_parts(message, key, send, ledger=self.queue)
            else:
                if delivery_id and not kwargs.get('reference_id'):
                    kwargs['reference_id'] = hashlib.sha256(key.encode()).hexdigest()
                result = self.adapter.deliver(token, message, **kwargs)
            if result.get("ok"):
                self.queue.mark_delivery_sent(key, remote_id=result.get('message_id'))
                if separate_context:
                    try:
                        self.adapter.record_delivery(token, message)
                    except Exception:
                        result['context_synced'] = False
            else:
                self.queue.mark_delivery_ambiguous(key)
            return result
        except Exception:
            self.queue.mark_delivery_ambiguous(key)
            return {"ok": False, "error": "delivery uncertain"}

    def status(self):
        return self.queue.status()

    def close(self, timeout=10):
        if self._closed:
            return True
        if self.pool is not None and not self.pool.close(timeout=timeout):
            return False
        if self.team is not None and not self.team.close(timeout=timeout):
            return False
        self.queue.close()
        if self._owner_fd is not None:
            os.close(self._owner_fd)
            self._owner_fd = None
        self._closed = True
        return True
