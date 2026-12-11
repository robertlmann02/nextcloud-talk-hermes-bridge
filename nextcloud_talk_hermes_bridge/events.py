"""Bounded JSON/event validation; durable replay admission belongs to job_queue.

Only call actor/event helpers AFTER webhook HMAC verification. A stable identity
inside arbitrary JSON is not authentication by itself.
"""
import hashlib
import json
import math
from .security import SecurityError


def identifier(value, label='identifier', limit=512):
    if not isinstance(value, str) or not 1 <= len(value) <= limit:
        raise SecurityError('invalid_' + label)
    if any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise SecurityError('invalid_' + label)
    return value


def stable_actor(event):
    """Never fall back to display-name `actor`/`actor_name` fields."""
    for key in ('actor_user_id', 'actor_identity', 'actor_id'):
        if event.get(key):
            return identifier(event[key], 'actor')
    raise SecurityError('missing_authenticated_actor')


def parse_json_body(raw, max_bytes=1048576, max_depth=20, max_nodes=10000,
                    max_string=65536):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= max_bytes:
        raise SecurityError('body_size_limit')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise SecurityError('duplicate_json_key')
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=unique,
                           parse_constant=lambda _: (_ for _ in ()).throw(SecurityError('invalid_number')))
    except (ValueError, UnicodeError, RecursionError):
        raise SecurityError('invalid_json') from None
    if not isinstance(value, dict):
        raise SecurityError('invalid_json_object')
    pending: list[tuple[object, int]] = [(value, 0)]
    count = 0
    while pending:
        node, depth = pending.pop()
        count += 1
        if count > max_nodes or depth > max_depth:
            raise SecurityError('json_complexity_limit')
        if isinstance(node, dict):
            for k, v in node.items():
                if len(k) > 256:
                    raise SecurityError('json_key_limit')
                pending.append((v, depth + 1))
        elif isinstance(node, list):
            pending.extend((v, depth + 1) for v in node)
        elif isinstance(node, str) and len(node) > max_string:
            raise SecurityError('json_string_limit')
        elif isinstance(node, float) and not math.isfinite(node):
            raise SecurityError('invalid_number')
    return value


def validate_event(event, max_message=28000):
    if not isinstance(event, dict):
        raise SecurityError('invalid_event')
    room = identifier(event.get('token'), 'room')
    actor = stable_actor(event)
    message = event.get('message', '')
    if not isinstance(message, str) or len(message) > max_message or '\x00' in message:
        raise SecurityError('invalid_message')
    return room, actor


def event_key(event, raw=None):
    """Collision-resistant scoped key, not an in-memory dedup assertion.

    Prefer a stable upstream event ID. If absent, signed raw body bytes must be
    provided. Persist key and work atomically in SQLiteJobQueue.enqueue; NEVER
    reserve this key in a separate volatile queue before accepting the request.
    Reactions need their own event ID; don't substitute target message ID.
    """
    room, actor = validate_event(event)
    upstream = event.get('event_id')
    if upstream is not None:
        identity = ['event', identifier(str(upstream), 'event')]
    elif isinstance(raw, bytes) and raw:
        identity = ['body', hashlib.sha256(raw).hexdigest()]
    else:
        raise SecurityError('missing_event_identity')
    payload = json.dumps([room, actor, identity], ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(payload.encode()).hexdigest()
