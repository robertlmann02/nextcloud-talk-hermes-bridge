"""Fail-closed *transport* policy for installed Hermes slash commands.

This module does not dispatch, authorize users, mutate sources, or implement
commands. Call ``classify_native_command`` after authenticating/normalizing Talk
text and again when constructing the native event. Reject a disallowed result
with ``SecurityError(result.reason)``; otherwise preserve the original text and
set MessageEvent.allow_gateway_control to result.allow_gateway_control.

All accepted messages (including commands) must still traverse BridgeRuntime's
durable queue and the runner-wired BasePlatformAdapter callback with the same
build_source provenance, actor, profile and grants as ordinary chat. The runner
alone checks slash access and applies busy/session policies. Never call a slash
executor directly or interpret this result as an authorization grant.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# An admission ceiling, NOT a command registry: definitions, aliases, gateway
# availability and busy behavior always come from installed Hermes. New upstream
# commands are intentionally not admitted automatically (e.g. background jobs,
# persistent approval changes, plugin/tool mutations, or global maintenance).
_ORDINARY_COMMANDS = frozenset({
    'help', 'commands', 'whoami', 'status', 'profile', 'usage', 'context',
    'new', 'model', 'resume', 'sessions', 'title', 'compress',
    'reasoning', 'personality', 'fast', 'insights', 'agents',
})
_PROTECTED_COMMANDS = frozenset({
    'yolo', 'approvals', 'restart', 'update', 'stop', 'approve', 'deny',
    'clarify', 'clarification', 'confirm', 'cancel', 'pause', 'discard',
})
_COMMAND_NAME = re.compile(r'[a-zA-Z][a-zA-Z0-9_-]*\Z', re.ASCII)


@dataclass(frozen=True)
class NativeCommandPolicy:
    """``allowed`` means transport-admissible, not user-authorized.

    ``canonical_name`` and ``busy_policy`` are upstream metadata only; consumers
    must not use them to replace the runner's dispatcher or choose a bypass lane.
    Ordinary text has allowed=True, is_command=False, and gateway controls off.
    Denied command text must be rejected, never downgraded to an agent prompt.
    """

    is_command: bool
    allowed: bool
    canonical_name: str | None = None
    busy_policy: str | None = None
    reason: str | None = None

    @property
    def allow_gateway_control(self) -> bool:
        return self.is_command and self.allowed


def classify_native_command(text: str) -> NativeCommandPolicy:
    """Classify normalized text without changing text, context, or authority.

    Only explicit leading slash tokens are eligible. Telegram ``@bot`` suffixes,
    paths and malformed tokens are refused, not silently repaired. Plain text
    retains allow_gateway_control=False, so attachment-reference stripping or
    pending approval/clarification interceptors cannot promote it to a control.
    Imports are lazy: native command support fails closed if Hermes is absent.
    """
    if not isinstance(text, str):
        return NativeCommandPolicy(False, False, reason='native_text_required')
    stripped = text.lstrip()
    if not stripped.startswith('/'):
        return NativeCommandPolicy(False, True)
    token = stripped.split(maxsplit=1)[0][1:]
    if not _COMMAND_NAME.fullmatch(token):
        return NativeCommandPolicy(True, False, reason='native_command_invalid')
    name = token.lower()
    if name in _PROTECTED_COMMANDS:
        return NativeCommandPolicy(True, False, canonical_name=name,
                                   reason='native_command_protected')
    try:
        from hermes_cli.commands import _is_gateway_available, resolve_command
        definition = resolve_command(name)
        if definition is None:
            return NativeCommandPolicy(True, False, reason='native_command_unknown')
        canonical = definition.name
        busy = definition.busy_policy
        if canonical in _PROTECTED_COMMANDS:
            return NativeCommandPolicy(True, False, canonical, busy,
                                       'native_command_protected')
        if canonical not in _ORDINARY_COMMANDS:
            return NativeCommandPolicy(True, False, canonical, busy,
                                       'native_command_not_admitted')
        if not _is_gateway_available(definition):
            return NativeCommandPolicy(True, False, canonical, busy,
                                       'native_command_unavailable')
        if busy not in {'dispatch', 'reject', 'interrupt_then_dispatch'}:
            return NativeCommandPolicy(True, False, canonical,
                                       reason='native_command_registry_unavailable')
        return NativeCommandPolicy(True, True, canonical, busy)
    except Exception:  # noqa: BLE001 - optional/versioned registry failures must fail closed.
        # Version/API mismatch or a config-gate lookup failure must never turn a
        # slash command into ordinary model input or an unrestricted control.
        return NativeCommandPolicy(True, False,
                                   reason='native_command_registry_unavailable')
