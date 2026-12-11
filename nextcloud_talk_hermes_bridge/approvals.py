"""Bounded, caller-bound approvals and clarification cards.

All actor_id arguments MUST come from an authenticated extracted event, never
from display names, quoted content or a callback's user-supplied actor claim.
Default decisions are once/deny. Session/always are returned only when BOTH
trusted operator policy and the native runtime advertise them at creation.
This manager never stores persistent grants or changes execution flags.
"""
import hashlib
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from .events import identifier


def safe_display(text):
    if not isinstance(text, str) or not text.strip() or len(text) > 8000:
        return None
    if re.search(r'password|passwd|secret|token|api[_-]?key|authorization|bearer|cookie|credential|-----BEGIN|://[^\s/]+@', text, re.I):
        return None
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f]', '', text).replace('```', "'''")[:2500]


@dataclass
class PendingApproval:
    request_id: str
    room_id: str
    actor_id: str
    run_id: str
    action_id: str
    prompt_digest: str
    expires_at: float
    kind: str
    allow_once: bool
    allowed_decisions: frozenset = frozenset({'once'})
    prompt_id: str = ''
    resolved_by: str = ''
    value: object = None
    resolved: bool = False
    event: threading.Event = field(default_factory=threading.Event, repr=False)


class ApprovalManager:
    def __init__(self, max_pending=128, clock=time.monotonic, admin_actor_ids=()):
        if not isinstance(max_pending, int) or max_pending < 1:
            raise ValueError('invalid_pending_limit')
        self.max_pending, self.clock = max_pending, clock
        if isinstance(admin_actor_ids, str):
            raise ValueError('admin_ids_require_collection')
        self.admin_actor_ids = frozenset(identifier(v, 'admin') for v in admin_actor_ids)
        self._pending, self._lock = {}, threading.RLock()

    def create(self, room_id, actor_id, run_id, action_id, prompt,
               timeout=300, kind='approval', allowed_decisions=('once',),
               native_advertised_decisions=('once',)):
        """Both decision lists are trusted adapter inputs, NEVER event fields.

        allowed_decisions comes from explicit operator policy; native advertised
        values come from the CLI approval prompt, not arbitrary prompt prose.
        Intersection makes omission of either persistent grant fail closed.
        """
        for value in (room_id, actor_id, run_id, action_id):
            identifier(value)
        if kind not in ('approval', 'clarify') or not 0 < timeout <= 300:
            raise ValueError('invalid_interaction')
        if not isinstance(prompt, str) or not 1 <= len(prompt) <= 8000:
            raise ValueError('invalid_prompt')
        if isinstance(allowed_decisions, str) or isinstance(native_advertised_decisions, str):
            raise ValueError('decisions_require_collections')
        allowed = frozenset(allowed_decisions)
        advertised = frozenset(native_advertised_decisions)
        if (allowed | advertised) - {'once', 'session', 'always'}:
            raise ValueError('invalid_approval_decision')
        safe = kind == 'approval' and safe_display(prompt) is not None
        decisions = allowed & advertised if safe else frozenset()
        with self._lock:
            self._expire()
            if len(self._pending) >= self.max_pending:
                raise ValueError('pending_limit')
            if any(not p.resolved and (p.room_id, p.actor_id, p.run_id, p.action_id) ==
                   (room_id, actor_id, run_id, action_id) for p in self._pending.values()):
                raise ValueError('action_already_pending')
            p = PendingApproval(secrets.token_hex(16), room_id, actor_id, run_id,
                                action_id, hashlib.sha256(prompt.encode()).hexdigest(),
                                self.clock() + timeout, kind,
                                'once' in decisions,
                                allowed_decisions=decisions)
            self._pending[p.request_id] = p
            return p

    def _expire(self):
        for key, p in list(self._pending.items()):
            if self.clock() >= p.expires_at:
                if not p.resolved:
                    p.resolved, p.value = True, None
                    p.event.set()
                del self._pending[key]

    def bind_prompt(self, request_id, prompt_id):
        """Call once with ID of the actual card posted by trusted transport."""
        identifier(str(prompt_id), 'prompt')
        with self._lock:
            self._expire()
            p = self._pending.get(request_id)
            if p is None or p.resolved or p.prompt_id:
                return False
            p.prompt_id = str(prompt_id)
            return True

    def _authorized(self, p, room_id, actor_id):
        return p.room_id == room_id and (p.actor_id == actor_id or
                (p.kind == 'approval' and actor_id in self.admin_actor_ids))

    def resolve(self, request_id, *, room_id, actor_id, run_id, action_id,
                prompt_digest, value, prompt_id=None):
        """Generic callback: caller authenticates actor independently, supplies
        exact request/run/action/digest binding; no payload-selected caller.
        """
        with self._lock:
            self._expire()
            p = self._pending.get(request_id)
            if p is None or p.resolved:
                return False
            if not self._authorized(p, room_id, actor_id):
                return False
            if (run_id, action_id, prompt_digest) != (
                    p.run_id, p.action_id, p.prompt_digest):
                return False
            if prompt_id is not None and (not p.prompt_id or str(prompt_id) != p.prompt_id):
                return False
            if p.kind == 'approval':
                if not isinstance(value, str) or (value != 'deny' and
                        value not in p.allowed_decisions):
                    return False
            elif value != 'deny' and (not isinstance(value, str) or not value.strip() or len(value) > 8000):
                return False
            p.value = None if value == 'deny' else value
            p.resolved_by = actor_id
            p.resolved = True
            p.event.set()
            return True

    def _resolve_card(self, p, room_id, actor_id, value, prompt_id=None):
        return self.resolve(p.request_id, room_id=room_id, actor_id=actor_id,
                            run_id=p.run_id, action_id=p.action_id,
                            prompt_digest=p.prompt_digest, value=value, prompt_id=prompt_id)

    def resolve_text(self, room_id, actor_id, text):
        """Return consumed=True even for invalid control commands: don't launch
        a model on a stale/foreign approval. No-ID fallback only if unambiguous.
        """
        if not isinstance(text, str):
            return False
        text = text.strip()
        if not re.match(r'^/(approve|deny|answer)(?:\s|$)', text):
            return False
        match = re.fullmatch(r'/(approve|deny|answer)(?:\s+([0-9a-f]{32}))?(?:\s+([\s\S]{1,8000}))?', text)
        if not match:
            return True
        verb, request_id, answer = match.groups()
        with self._lock:
            self._expire()
            candidates = [p for p in self._pending.values() if not p.resolved and
                          self._authorized(p, room_id, actor_id) and
                          (not request_id or p.request_id == request_id)]
            if len(candidates) != 1:
                return True
            p = candidates[0]
            value = 'deny' if verb == 'deny' else ('once' if verb == 'approve' and answer in (None, 'once') else answer)
            if verb == 'approve' and (p.kind != 'approval' or answer not in (None, 'once', 'session', 'always')):
                return True
            if verb == 'answer' and p.kind != 'clarify':
                return True
            if verb == 'deny' and answer is not None:
                return True
            self._resolve_card(p, room_id, actor_id, value)
        return True

    def resolve_reaction(self, room_id, actor_id, prompt_id, reaction):
        value = {'👍': 'once', '✅': 'once', '🔁': 'session', '👎': 'deny', '❌': 'deny', '🛑': 'deny'}.get(reaction)
        if value is None:
            return False
        with self._lock:
            self._expire()
            candidates = [p for p in self._pending.values() if not p.resolved and p.kind == 'approval'
                          and p.prompt_id and p.prompt_id == str(prompt_id)
                          and self._authorized(p, room_id, actor_id)]
            return len(candidates) == 1 and self._resolve_card(candidates[0], room_id, actor_id, value, prompt_id)

    def wait(self, pending):
        pending.event.wait(max(0, pending.expires_at - self.clock()))
        with self._lock:
            # Expiry always wins; restarted process has no pending approvals.
            value = pending.value if pending.resolved and self.clock() < pending.expires_at else None
            self._pending.pop(pending.request_id, None)
            pending.value = None  # wait/result is also single-use
            return value

    def cancel_run(self, run_id):
        with self._lock:
            for key, p in list(self._pending.items()):
                if p.run_id == run_id:
                    p.resolved, p.value = True, None
                    p.event.set()
                    del self._pending[key]
