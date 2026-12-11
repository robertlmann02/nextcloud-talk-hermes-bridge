"""Validated, dependency-free bridge settings.

Secrets are deliberately not retained in this object or its diagnostic summary.
Explicit environment preferences take precedence over secure fresh-install defaults.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
from typing import Mapping


class ConfigurationError(ValueError):
    """An invalid setting; errors name the key, never echo its supplied value."""


def boolean(env: Mapping[str, str], name: str, default: bool) -> bool:
    if name not in env:
        return default
    value = str(env[name]).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"{name} must be a boolean")


def integer(env: Mapping[str, str], name: str, default: int, lower: int, upper: int) -> int:
    try:
        value = int(env[name]) if name in env else default
    except (ValueError, TypeError):
        raise ConfigurationError(f"{name} must be an integer") from None
    if not lower <= value <= upper:
        raise ConfigurationError(f"{name} must be between {lower} and {upper}")
    return value


@dataclass(frozen=True, slots=True)
class BridgeSettings:
    state_dir: Path
    queue_db: Path
    workers: int
    max_pending_jobs: int
    max_concurrent_jobs: int
    order_per_room: bool
    max_request_bytes: int
    max_http_connections: int
    socket_timeout_seconds: int
    rate_limit_per_minute: int
    output_max_chars: int
    result_retention_hours: int
    receipt_retention_days: int
    log_conversations: bool
    log_max_bytes: int
    log_backup_count: int
    yolo: bool
    accept_hooks: bool
    approval_prompts: bool
    approval_timeout: int
    soft_timeout: int
    hard_timeout: int
    heartbeat_interval: int
    session_source: str
    bridge_identity: str
    toolsets: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "BridgeSettings":
        values = os.environ if env is None else env
        state = Path(values.get("APP_PERSISTENT_STORAGE") or values.get("TALK_BRIDGE_STATE_DIR")
                     or str(Path.home() / ".local/state/nextcloud-talk-hermes-bridge")).expanduser()
        queue_db = Path(values.get("TALK_QUEUE_DB") or str(state / "bridge.sqlite3")).expanduser()
        workers = integer(values, "TALK_WORKERS", 2, 1, 32)
        source = str(values.get("HERMES_SESSION_SOURCE", "tool")).strip()
        if source not in {"tool", "cli"}:
            raise ConfigurationError("HERMES_SESSION_SOURCE must be tool or cli")
        # HERMES_SOURCE remains the descriptive adapter identity for legacy configs.
        # It is not passed as an unsupported native session-source enum.
        identity = str(values.get("HERMES_SOURCE", "nextcloud-talk-hermes-bridge"))
        if not identity or len(identity) > 256 or any(ord(c) < 32 for c in identity):
            raise ConfigurationError("HERMES_SOURCE must be a bounded single-line identity")
        tools = str(values["HERMES_TOOLSETS"]) if "HERMES_TOOLSETS" in values else "web,vision"
        if len(tools) > 4096 or any(ord(c) < 32 for c in tools):
            raise ConfigurationError("HERMES_TOOLSETS must be a bounded single-line list")
        return cls(
            state_dir=state, queue_db=queue_db, workers=workers,
            max_pending_jobs=integer(values, "TALK_MAX_PENDING_JOBS", 128, 1, 10000),
            max_concurrent_jobs=integer(values, "TALK_MAX_CONCURRENT_JOBS", workers, 1, workers),
            order_per_room=boolean(values, "TALK_ORDER_PER_ROOM", True),
            max_request_bytes=integer(values, "TALK_MAX_REQUEST_BYTES", 1048576, 1024, 33554432),
            max_http_connections=integer(values, "TALK_HTTP_MAX_CONNECTIONS", 16, 1, 128),
            socket_timeout_seconds=integer(values, "TALK_HTTP_TIMEOUT", 15, 1, 300),
            rate_limit_per_minute=integer(values, "TALK_RATE_LIMIT_PER_MINUTE", 60, 1, 6000),
            output_max_chars=integer(values, "TALK_OUTPUT_MAX_CHARS", 262144, 1024, 4194304),
            result_retention_hours=integer(values, "TALK_RESULT_RETENTION_HOURS", 48, 0, 8760),
            receipt_retention_days=integer(values, "TALK_RECEIPT_RETENTION_DAYS", 365, 1, 3650),
            log_conversations=boolean(values, "TALK_LOG_CONVERSATIONS", False),
            log_max_bytes=integer(values, "TALK_LOG_MAX_BYTES", 5242880, 1024, 1073741824),
            log_backup_count=integer(values, "TALK_LOG_BACKUP_COUNT", 3, 1, 100),
            yolo=boolean(values, "HERMES_YOLO", False),
            accept_hooks=boolean(values, "HERMES_ACCEPT_HOOKS", False),
            approval_prompts=boolean(values, "TALK_APPROVAL_PROMPTS", True),
            approval_timeout=integer(values, "TALK_APPROVAL_TIMEOUT", 300, 1, 86400),
            soft_timeout=integer(values, "TALK_BRIDGE_SOFT_TIMEOUT", 180, 1, 2678400),
            hard_timeout=integer(values, "TALK_BRIDGE_HARD_TIMEOUT", 86400, 1, 2678400),
            heartbeat_interval=integer(values, "TALK_BRIDGE_BACKGROUND_HEARTBEAT", 180, 1, 86400),
            session_source=source, bridge_identity=identity, toolsets=tools,
        )

    def public_summary(self) -> dict[str, int | bool | str]:
        """Operational bounds only; no paths, actors, rooms, prompts or credentials."""
        return {
            "workers": self.workers, "max_pending_jobs": self.max_pending_jobs,
            "max_concurrent_jobs": self.max_concurrent_jobs, "order_per_room": self.order_per_room,
            "max_request_bytes": self.max_request_bytes, "max_http_connections": self.max_http_connections,
            "socket_timeout_seconds": self.socket_timeout_seconds, "hard_timeout_seconds": self.hard_timeout,
            "log_conversations": self.log_conversations, "yolo": self.yolo,
            "accept_hooks": self.accept_hooks, "approval_prompts": self.approval_prompts,
            "session_source": self.session_source,
        }
