"""Private rotating JSON metadata logs; never format raw messages/exceptions.

The default formatter ignores msg, args, exc_info and unapproved extra fields.
No conversation logging option is offered here: add a separate explicitly
reviewed private sink if an operator needs content diagnostics.
"""
import json
import logging
import logging.handlers
import math
import os
import re
import stat
from pathlib import Path


_ALLOWED = frozenset({'status', 'method', 'route', 'duration_ms', 'body_bytes',
                      'queue_depth', 'attempt', 'returncode', 'timed_out',
                      'cancelled', 'truncated', 'error_code'})
_ROUTES = frozenset({'/health', '/heartbeat', '/ready', '/metrics', '/init', '/enabled', '/webhook', '/deliver'})


def redact(value, secrets=()):
    """Optional display redaction, not permission to log arbitrary content."""
    text = str(value)[:4096]
    for secret in secrets:
        if secret:
            text = text.replace(secret, '[REDACTED]')
    text = re.sub(r'(?i)(bearer\s+|(?:password|token|secret|api[_-]?key)\s*[:=]\s*)[^\s,;]+', r'\1[REDACTED]', text)
    text = re.sub(r'://[^\s/]+@', '://[REDACTED]@', text)
    return text


class MetadataFormatter(logging.Formatter):
    def format(self, record):
        # Event labels also must be operator/static identifiers, not user prose.
        event = getattr(record, 'event', 'diagnostic')
        if not isinstance(event, str) or not re.fullmatch(r'[a-z][a-z0-9_.]{0,63}', event):
            event = 'diagnostic'
        data = {'time': round(record.created, 3), 'level': record.levelname, 'event': event}
        meta = getattr(record, 'metadata', {})
        if isinstance(meta, dict):
            for key in _ALLOWED & meta.keys():
                value = meta[key]
                if key == 'route' and isinstance(value, str) and value in _ROUTES:
                    data[key] = value
                elif key == 'method' and value in ('GET', 'POST', 'PUT', 'DELETE'):
                    data[key] = value
                elif key == 'error_code' and isinstance(value, str) and re.fullmatch(r'[a-z_]{1,64}', value):
                    data[key] = value
                elif isinstance(value, (bool, int)) or (isinstance(value, float) and math.isfinite(value)):
                    # Do not allow overriding formatter's time/event/level fields.
                    data[key] = value
        return json.dumps(data, sort_keys=True, separators=(',', ':'))


class PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    def _open(self):
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, 'O_NOFOLLOW', 0)
        fd = os.open(self.baseFilename, flags, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
                raise ValueError('unsafe_log_file')
            os.fchmod(fd, 0o600)
            return os.fdopen(fd, 'a', encoding='utf-8')
        except BaseException:
            os.close(fd)
            raise


def configure_logging(directory, logger_name='talk_bridge.metadata', max_bytes=1048576, backups=3,
                      *, filename='bridge.jsonl', manage_directory_permissions=True):
    """Default to a dedicated private directory and mode-0600 log files.

    Explicit legacy log locations may retain parent permissions; never chmod a
    shared parent. Ancestors must be trusted: this is not a same-UID sandbox.
    """
    if not isinstance(max_bytes, int) or max_bytes < 128 or not isinstance(backups, int) or not 1 <= backups <= 100:
        raise ValueError('invalid_rotation_limit')
    if not isinstance(filename, str) or not filename or Path(filename).name != filename or filename in ('.', '..'):
        raise ValueError('invalid_log_filename')
    path = Path(directory)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError('unsafe_log_directory')
    if manage_directory_permissions:
        path.chmod(0o700)
    logger = logging.getLogger(logger_name)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = PrivateRotatingFileHandler(path / filename, maxBytes=max_bytes,
                                         backupCount=backups, encoding='utf-8')
    handler.setFormatter(MetadataFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger


class PrivateContentFormatter(logging.Formatter):
    """Explicit opt-in diagnostics; never used by the metadata logger."""
    def __init__(self, known_secrets=()):
        super().__init__()
        self.known_secrets = tuple(value for value in known_secrets if isinstance(value, str) and value)

    def format(self, record):
        text = redact(record.getMessage(), self.known_secrets)
        text = re.sub(r'(?i)([\"\x27](?:password|token|secret|api[_-]?key|authorization)[\"\x27]\s*:\s*)[\"\x27][^\"\x27]*[\"\x27]',
                      r'\1"[REDACTED]"', text)
        text = re.sub(r'(?i)(authorization\s*[:=]\s*)(?:basic\s+)?[^\s,;]+', r'\1[REDACTED]', text)
        text = re.sub(r'\b(?:gh[pousr]_[A-Za-z0-9_]{16,}|sk-[A-Za-z0-9_-]{16,}|xox[baprs]-[A-Za-z0-9-]{16,})\b',
                      '[REDACTED]', text)
        return json.dumps({'time': round(record.created, 3), 'level': record.levelname, 'message': text},
                          ensure_ascii=False, separators=(',', ':'))


def configure_private_content_logging(directory, *, enabled=False, known_secrets=(),
                                      max_bytes=1048576, backups=3):
    """Return None without touching disk unless the operator explicitly opts in.

    Content may still contain personal information. Keep this separate private
    directory out of Git, support bundles and ordinary operational diagnostics.
    Redaction is defense in depth, not a complete secret-classification engine.
    """
    if not enabled:
        return None
    path = Path(directory)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError('unsafe_log_directory')
    path.chmod(0o700)
    if not isinstance(max_bytes, int) or max_bytes < 128 or not isinstance(backups, int) or not 1 <= backups <= 100:
        raise ValueError('invalid_rotation_limit')
    logger = logging.getLogger('talk_bridge.private_content')
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = PrivateRotatingFileHandler(path / 'private-content.jsonl', maxBytes=max_bytes,
                                         backupCount=backups, encoding='utf-8')
    handler.setFormatter(PrivateContentFormatter(known_secrets))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger
