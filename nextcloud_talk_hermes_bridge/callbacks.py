"""Attended SDK callbacks on authenticated Talk events; no frontend choices.

Call resolve() only after webhook authentication and before queue admission.
It consumes every /answer command (even stale/unauthorized ones), so an answer
never becomes a new model prompt or waits behind its own suspended job.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import queue
import secrets
import threading
import time
from typing import Any

from .approvals import safe_display
from .events import validate_event
from .hermes_client import ApprovalRequest
from .sdk_client import Binding, CallbackRequest


@dataclass
class _Card:
    request: CallbackRequest
    execution: Any
    expires_at: float
    ready: threading.Event = field(default_factory=threading.Event)
    answer: str | None = None


class CallbackBroker:
    def __init__(self, runtime, *, timeout=300, max_pending=64, max_answer_bytes=28000,
                 clock=time.monotonic):
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 86400:
            raise ValueError('Invalid clarification deadline')
        if type(max_pending) is not int or not 1 <= max_pending <= 1024:
            raise ValueError('Invalid callback capacity')
        if type(max_answer_bytes) is not int or not 1 <= max_answer_bytes <= 28000:
            raise ValueError('Invalid answer limit')
        self.runtime, self.clock = runtime, clock
        self.timeout = float(timeout)
        self.max_pending, self.max_answer_bytes = max_pending, max_answer_bytes
        self._cards = {}
        self._lock = threading.Lock()

    def _live(self, card):
        request, execution = card.request, card.execution
        return (self.clock() < card.expires_at
                and not getattr(self.runtime, '_closed', False)
                and not request.cancel_event.is_set()
                and not execution.cancellation.is_set())

    def _prune(self):
        for ident, card in list(self._cards.items()):
            if not self._live(card):
                del self._cards[ident]
                card.ready.set()

    def resolve(self, event) -> bool:
        """Consume /answer controls; only the exact live owner can resolve one."""
        if not isinstance(event, dict) or event.get('event_kind', 'message') != 'message':
            return False
        text = event.get('message', '')
        if not isinstance(text, str):
            return False
        parts = text.strip().split(None, 2)
        if not parts or parts[0] != '/answer':
            return False
        # Fail closed, but consume invalid answers instead of enqueueing secrets.
        if len(parts) != 3 or not parts[2].strip():
            return True
        try:
            room, actor = validate_event(event)
            if not self.runtime.policy.evaluate(event).allowed:
                return True
            if len(parts[2].encode('utf-8')) > self.max_answer_bytes:
                return True
        except (ValueError, TypeError):
            return True
        with self._lock:
            self._prune()
            card = self._cards.get(parts[1])
            if card is None:
                return True
            binding = card.request.binding
            if (room, actor) != (binding.room_id, binding.actor_id):
                return True
            # Binding is captured from the execution, not supplied in answer text.
            if event.get('run_id', binding.run_id) != binding.run_id:
                return True
            if not self._live(card):
                return True
            del self._cards[parts[1]]
            card.answer = parts[2]
            card.ready.set()
        return True

    def callback(self, request, execution) -> str | None:
        """Return only native once/deny or free text; never persistent grants."""
        deny = 'deny' if request.kind == 'approval' else ''
        expected = Binding(execution.job_id, execution.decision.actor_id, execution.decision.room_id)
        if (execution.runtime is not self.runtime or request.binding != expected
                or request.cancel_event.is_set() or execution.cancellation.is_set()
                or getattr(self.runtime, '_closed', False)):
            return deny
        if request.kind == 'approval':
            # Append our own final choice line: model display cannot advertise
            # session/always grants through the legacy CLI choice parser.
            approval = ApprovalRequest.from_prompt(request.display + '\nChoice [o/d]:',
                                                   request.cancel_event, queue.Queue(1))
            answer = self.runtime.request_approval(approval, execution)
            if request.cancel_event.is_set() or execution.cancellation.is_set():
                return 'deny'
            return 'once' if answer == 'o' else 'deny'
        if request.kind != 'clarify':
            return None
        displayed = safe_display(self.runtime.adapter._redact_approval_text(request.display))
        if displayed is None:
            return ''
        card = _Card(request, execution, self.clock() + self.timeout)
        with self._lock:
            self._prune()
            if len(self._cards) >= self.max_pending or any(
                    other.request.binding.run_id == expected.run_id for other in self._cards.values()):
                return ''
            ident = secrets.token_hex(24)
            while ident in self._cards:
                ident = secrets.token_hex(24)
            self._cards[ident] = card
        try:
            text = ('Clarification ' + ident + ':\n' + displayed
                    + '\nReply /answer ' + ident + ' <your answer>'
                    + '\nOnly the requesting user in this room may answer. This card expires.')
            if self.runtime.adapter.post(expected.room_id, text) not in {200, 201}:
                return ''
            while not card.ready.wait(.05):
                if not self._live(card):
                    return ''
            # Cancellation wins a concurrent answer; expired cards never resolve.
            return card.answer if self._live(card) and card.answer is not None else ''
        finally:
            with self._lock:
                self._cards.pop(ident, None)


_BROKER_LOCK = threading.Lock()


def get_broker(runtime):
    """One bounded, in-memory broker per runtime; no module-global card state."""
    with _BROKER_LOCK:
        broker = getattr(runtime, '_sdk_callback_broker', None)
        if broker is None:
            timeout = min(runtime.settings.approval_timeout, 300)
            broker = CallbackBroker(runtime, timeout=timeout)
            runtime._sdk_callback_broker = broker
        return broker
