"""Bridge-owned file primitives. Never migrate an external provider database."""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile

SCHEMA_VERSION = 2


def key(*parts):
    """Unambiguous exact-input key (no case folding or lossy sanitization)."""
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


@contextlib.contextmanager
def file_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def atomic_write(path, text):
    """Fsync + same-directory replacement; failure leaves original intact."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".context-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def bounded_text(text, chars, tokens=None):
    """UTF-8 byte upper bound on tokens; no tokenizer/network dependency.

    One byte per token is intentionally conservative, including CJK/emoji.
    This is a budget bound, not a model-specific token-count estimate.
    """
    text = text[:max(0, chars)]
    if tokens is not None:
        text = text.encode("utf-8")[:max(0, tokens)].decode("utf-8", errors="ignore")
    return text

def atomic_append(path, line, keep=0):
    """Stream the retained history into a replacement; caller holds its lock."""
    import shutil
    from collections import deque
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=".context-", dir=path.parent)
    try:
        with os.fdopen(fd, "w+b") as out:
            if path.exists():
                with path.open("rb") as old:
                    if keep:
                        previous = list(deque(old, maxlen=max(0, keep - 1))) if keep > 1 else []
                        out.writelines(previous)
                    else:
                        shutil.copyfileobj(old, out, 65536)
            if out.tell():
                out.seek(-1, os.SEEK_END)
                last = out.read(1)
                if last != b"\n":
                    out.write(b"\n")
            out.write(line.encode("utf-8"))
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
