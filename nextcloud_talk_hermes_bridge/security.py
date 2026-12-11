"""Small fail-closed authentication and HTTP-boundary helpers (stdlib only).

AppAPI contract: Nextcloud developer manual, exapp_development/tech_details/
Authentication.html and development_overview/ExAppLifecycle.html. Credentials
are base64(userid:APP_SECRET), NOT HTTP Basic or the Talk webhook secret.
Transport must use TLS or a trusted local proxy; credentials are replayable.
"""
import base64
import binascii
import hashlib
import hmac
import math
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass


class SecurityError(ValueError):
    """A request failed validation; message is a safe machine-readable reason."""


def header(headers, name):
    """Case-insensitive lookup; reject duplicate security/framing headers."""
    values = [v for k, v in headers.items() if k.lower() == name.lower()]
    if len(values) > 1:
        raise SecurityError('duplicate_header')
    return values[0] if values else ''


def verify_talk_hmac(headers, raw, secret):
    try:
        rnd = header(headers, 'X-Nextcloud-Talk-Random')
        signature = header(headers, 'X-Nextcloud-Talk-Signature')
        if not isinstance(raw, bytes) or not secret or not isinstance(rnd, str):
            return False
        if not 1 <= len(rnd) <= 256 or not re.fullmatch(r'[\x21-\x7e]+', rnd):
            return False
        if not isinstance(signature, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', signature):
            return False
        expected = hmac.new(secret.encode(), rnd.encode() + raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature.lower())
    except (SecurityError, TypeError, AttributeError, UnicodeError):
        return False


def verify_bearer(headers, secret):
    try:
        value = header(headers, 'Authorization')
        return bool(secret and isinstance(value, str) and
                    hmac.compare_digest(value.encode(), ('Bearer ' + secret).encode()))
    except (SecurityError, AttributeError, TypeError, UnicodeError):
        return False


@dataclass(frozen=True)
class AppAPIIdentity:
    user_id: str


def authenticate_appapi(headers, app_secret, app_id=None):
    """Return shared-secret-authenticated identity or None, including system ''.

    An AppAPI user ID is not a Talk actor or an automatic administrator grant.
    When app_id is supplied, require matching EX-APP-ID and EX-APP-VERSION,
    as in the official nc_py_api incoming sign_check implementation.
    """
    try:
        value = header(headers, 'AUTHORIZATION-APP-API')
        if not app_secret or not isinstance(value, str) or not 1 <= len(value) <= 8192:
            return None
        decoded = base64.b64decode(value, validate=True).decode('utf-8')
        user, sep, secret = decoded.partition(':')
        if not sep or len(user) > 512 or any(ord(c) < 32 for c in user):
            return None
        if not hmac.compare_digest(secret.encode(), app_secret.encode()):
            return None
        supplied_id = header(headers, 'EX-APP-ID')
        if app_id and (supplied_id != app_id or not header(headers, 'EX-APP-VERSION')):
            return None
        return AppAPIIdentity(user)
    except (SecurityError, ValueError, TypeError, AttributeError, UnicodeError, binascii.Error):
        return None


def authorize_lifecycle(method, path, headers, app_secret, app_id=None):
    """Public GET heartbeat/health only; authenticate init/enabled mutations.

    Path must be URL-parsed by handler first; preserve PUT /enabled?enabled=1|0
    and POST /init response formats. No Talk-secret fallback.
    """
    if method == 'GET' and path in ('/heartbeat', '/health'):
        return True
    if (method, path) not in {('POST', '/init'), ('PUT', '/enabled')}:
        return False
    return authenticate_appapi(headers, app_secret, app_id) is not None


def validated_content_length(headers, max_bytes=1048576, allow_empty=False):
    """Validate BEFORE reading; reject transfer encoding and ambiguous framing."""
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 1:
        raise ValueError('invalid_body_limit')
    if header(headers, 'Transfer-Encoding'):
        raise SecurityError('unsupported_transfer_encoding')
    if allow_empty and not any(k.lower() == 'content-length' for k, _ in headers.items()):
        return 0
    value = header(headers, 'Content-Length')
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,12}', value):
        raise SecurityError('invalid_content_length')
    length = int(value)
    if length > max_bytes or (length == 0 and not allow_empty):
        raise SecurityError('body_size_limit')
    return length


class RateLimiter:
    """Thread-safe bounded token buckets; fail closed on new-key exhaustion.

    Key by actual peer IP pre-auth and by authenticated actor/room post-auth,
    never trust client-supplied forwarded headers. Process-local, not durable.
    """
    def __init__(self, capacity: float = 20, refill_per_second: float = 1, max_keys=4096,
                 idle_seconds=600, clock=time.monotonic):
        if (not all(math.isfinite(x) and x > 0 for x in
                    (capacity, refill_per_second, max_keys, idle_seconds)) or
                int(max_keys) != max_keys):
            raise ValueError('invalid_rate_limit')
        self.capacity, self.refill = capacity, refill_per_second
        self.max_keys, self.idle, self.clock = int(max_keys), idle_seconds, clock
        self._buckets, self._lock = OrderedDict(), threading.Lock()

    def allow(self, key, cost=1):
        if not isinstance(key, str) or not 1 <= len(key) <= 512:
            return False
        if not math.isfinite(cost) or not 0 < cost <= self.capacity:
            return False
        with self._lock:
            now = self.clock()
            while self._buckets:
                first = next(iter(self._buckets))
                if now - self._buckets[first][1] <= self.idle:
                    break
                self._buckets.popitem(last=False)
            previous = self._buckets.pop(key, None)
            if previous is None and len(self._buckets) >= self.max_keys:
                return False
            tokens, stamp = previous or (self.capacity, now)
            tokens = min(self.capacity, tokens + max(0, now - stamp) * self.refill)
            allowed = tokens >= cost
            self._buckets[key] = (tokens - cost if allowed else tokens, now)
            return allowed
