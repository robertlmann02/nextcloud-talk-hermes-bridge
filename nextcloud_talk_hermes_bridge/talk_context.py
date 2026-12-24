#!/usr/bin/env python3
"""Small deterministic context layer for Nextcloud Talk bridges.

Keeps per-room recent turns and a lightweight working context so one-shot
Hermes bridge invocations can understand follow-ups like "make it shorter" or
"continue that" without relying on the model to rediscover prior context.
"""
import json
import os
import re
import sqlite3
import logging
from .job_queue import RequiredMemoryUnavailable
import time
from pathlib import Path
import uuid
from .context_store import key, file_lock, atomic_write, atomic_append, bounded_text, SCHEMA_VERSION

DEFAULT_MAX_HISTORY = 80
DEFAULT_CONTEXT_TURNS = 24
MAX_MESSAGE_CHARS = 2400
MAX_PACKET_CHARS = 9000


def _safe_token(token: str) -> str:
    token = token or "default"
    return (re.sub(r"[^A-Za-z0-9_.-]+", "_", token)[:40] or "default") + "-" + key(token)


def _base_dir(app_name: str | None = None) -> Path:
    root = os.environ.get("TALK_CONTEXT_DIR")
    if root:
        return Path(root)
    app = app_name or os.environ.get("TALK_CONTEXT_APP") or Path.cwd().name or "talk-bot"
    return Path.home() / ".local" / "share" / "nextcloud-talk-context" / app


def _legacy_paths(token, app_name=None):
    # Exact old spelling for read-only compatibility; never rewrite these files.
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", token or "default")[:80] or "default"
    base = _base_dir(app_name)
    return base / f"{safe}.jsonl", base / f"{safe}.working.json"


def _paths(token: str, app_name: str | None = None, namespace=None, user_id=None):
    base = _base_dir(app_name)
    scope = _memory_namespace(namespace, user_id)
    safe = _safe_token(token) + "-" + key(scope)
    return base / f"{safe}.jsonl", base / f"{safe}.working.json"


def _history_sources(token, app_name, namespace=None, user_id=None):
    paths = _paths(token, app_name, namespace, user_id)
    # Unscoped legacy files cannot establish user ownership. Never read them
    # for an actor-isolated request. Namespaced v2 files never fall back to
    # another v2 namespace. Legacy raw tokens were irreversibly sanitized.
    legacy = _legacy_paths(token, app_name) if user_id is None and namespace is None and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", token) and not Path(str(paths[0]) + ".reset").exists() else (None, None)
    return paths, legacy


def _truncate(text: str, limit: int = MAX_MESSAGE_CHARS) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit // 2].rstrip() + "\n...[truncated]...\n" + text[-limit // 2 :].lstrip()


def append_turn(token: str, role: str, actor: str, message: str, message_id: int = 0, app_name: str | None = None, namespace: str | None = None, user_id: str | None = None) -> None:
    if not (message or "").strip():
        return
    history_path, working_path = _paths(token, app_name, namespace, user_id)
    record = {
        "schemaVersion": SCHEMA_VERSION, "ts": int(time.time()), "role": role,
        "actor": actor or role, "message": message.strip(),
        "message_id": int(message_id or 0),
    }
    with file_lock(history_path):
        # Preserve unknown/malformed historical lines verbatim. Retention is
        # opt-in and applies only to the new bridge-owned short-term log.
        keep = max(0, int(os.environ.get("TALK_CONTEXT_RETENTION_TURNS", "0")))
        atomic_append(history_path, json.dumps(record, ensure_ascii=False) + "\n", keep)
        _update_working(working_path, record)


def reset_context(token: str, app_name: str | None = None, namespace=None, user_id=None) -> int:
    """Delete short-term room history/working-state files for a Talk room."""
    removed = 0
    paths = _paths(token, app_name, namespace, user_id)
    with file_lock(paths[0]):
        atomic_write(Path(str(paths[0]) + ".reset"), json.dumps({"schemaVersion": SCHEMA_VERSION, "operation": "reset", "legacyReadDisabled": True}))
        for path in paths:
            if path.exists():
                path.unlink()
                removed += 1
    # Historical legacy files remain untouched, including on reset.
    return removed


def _read_history(path: Path, limit: int = DEFAULT_CONTEXT_TURNS):
    if not path.exists():
        return []
    if limit <= 0:
        return []
    from collections import deque
    with path.open(encoding="utf-8", errors="replace") as stream:
        lines = list(deque(stream, maxlen=min(limit, 200)))
    out = []
    for line in lines:
        try:
            row = json.loads(line)
            if isinstance(row, dict):
                out.append(row)
        except Exception:
            continue
    return out


def _trim_history(path: Path, max_records: int = DEFAULT_MAX_HISTORY) -> None:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(lines) > max_records:
            atomic_write(path, "\n".join(lines[-max_records:]) + "\n")
    except Exception:
        pass


def _update_working(path: Path, record: dict) -> None:
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception:
        state = {}
    _state_for_record(state, record)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(state, ensure_ascii=False, indent=2))


def _state_for_record(state, record):
    msg = record.get("message", "")
    role = record.get("role", "")
    actor = record.get("actor", role)
    state["schemaVersion"] = SCHEMA_VERSION
    state["migrationLedger"] = [{"version": SCHEMA_VERSION, "operation": "bridge-owned-state"}]
    state["updated_at"] = record.get("ts")
    if role == "user":
        if not _looks_like_followup(msg):
            # Do not carry an old answer/topic into the next task's follow-ups.
            state.pop("current_topic_hint", None)
            state.pop("last_assistant_reply", None)
            if not _looks_like_new_topic_or_greeting(msg):
                state["current_topic_hint"] = _truncate(msg, 600)
        state["last_user_actor"] = actor
        state["last_user_message"] = msg
    elif role == "assistant":
        state["last_assistant_reply"] = _truncate(msg, 1200)


def _looks_like_new_topic_or_greeting(text: str) -> bool:
    """Recognize standalone greetings, not greeting-prefixed requests."""
    t = re.sub(r"\s+", " ", (text or "").strip().lower()).replace("’", "'")
    t = t.strip(".!? \"'")
    return bool(re.fullmatch(
        r"(?:(?:let'?s )?try again[, .]*)?(?:hi|hello|hey|good morning|good afternoon|good evening)",
        t,
    ))


def _looks_like_followup(text: str) -> bool:
    """Conservative English heuristic; explicit references beat action verbs.

    Keep short acknowledgements/ambiguous fragments, but do not assume every
    short standalone question or instruction refers to the previous task.
    Never use device, business, person, or profile name allowlists here.
    """
    if _looks_like_new_topic_or_greeting(text):
        return False
    t = re.sub(r"\s+", " ", (text or "").strip().lower())
    if re.search(
        r"\b(?:that|it|this|those|these|previous|earlier|before|same|continue|"
        r"shorter|longer|again|option)\b|\blast night\b|\btake out\b|"
        r"\bdid you forget\b|\bthe (?:response|file|message)\b", t,
    ):
        return True
    # Generic request shapes work for arbitrary named resources ("check atlas")
    # and avoid substring matches such as 'it' inside 'website'.
    if re.match(
        r"^(?:(?:hi|hello|hey)[, !]+)?(?:please )?"
        r"(?:(?:can|could|would|will) you\b|"
        r"(?:check|reach|connect|ssh|login|open|fix|restart|verify|test|try|"
        r"look at|go to|write|draft|create|explain|find|show|tell|install|"
        r"update|delete|remove|list|search|summarize)\b|"
        r"(?:what|when|where|who|why|how|is|are|does|do)\b)", t,
    ):
        return False
    return len(t.split()) <= 8


def build_context_packet(
    token: str,
    app_name: str,
    assistant_name: str,
    max_turns: int = DEFAULT_CONTEXT_TURNS,
    current_message: str = "",
    namespace: str | None = None,
    include_history: bool = True,
    user_id: str | None = None,
    max_tokens: int | None = None,
    context_namespace: str | None = None,
) -> str:
    # Historically `namespace` selected provider memory only, not JSONL.
    # Explicit context_namespace opts into namespace-scoped history without
    # breaking old append_turn(...)/build_context_packet(namespace=...) pairs.
    history_namespace = namespace if user_id is not None else context_namespace
    (history_path, working_path), legacy = _history_sources(token, app_name, history_namespace, user_id)
    current_is_followup = not current_message.strip() or _looks_like_followup(current_message)
    records = _read_history(history_path, max(1, min(max_turns, 200))) if current_is_followup else []
    if legacy[0] and legacy[0].exists() and legacy[0] != history_path:
        records = (_read_history(legacy[0], max_turns) + records)[-max(1, min(max_turns, 200)):]
    history = records if include_history and max_turns > 0 else []
    # Keep follow-ups inside the newest task boundary without deleting the log.
    for index in range(len(history) - 1, -1, -1):
        if history[index].get("role") == "user" and not _looks_like_followup(history[index].get("message", "")):
            history = history[index:]
            break
    # JSONL is the canonical commit. Working JSON is only an atomic cache;
    # reconstruct it after a crash/failure between the two replacements.
    working = {}
    if current_is_followup and not records and legacy[1] and legacy[1].exists():
        try:
            saved = json.loads(legacy[1].read_text(encoding="utf-8"))
            working = saved if isinstance(saved, dict) else {}
        except (ValueError, OSError):
            pass
    if current_is_followup:
        for record in records:
            _state_for_record(working, record)

    lines = [
        "NEXTCLOUD TALK CONTEXT PACKET",
        f"Assistant/persona for this bridge: {assistant_name}.",
        f"Room token/session key: {_safe_token(token)}.",
        "CONTEXT PRIORITY / STALE-CONTEXT GUARD:",
        "1. Newest user message controls the task.",
        "2. Room state is background only; ignore stale/unrelated items.",
        "3. For vague follow-ups (that/it/continue/what we had before), resolve from the most relevant evidence, not just the latest room topic.",
        "4. For page/repo/file/GitHub/before wording, use tools when available: session_search for prior wording, then the original source or git history as source of truth.",
        "5. If room state conflicts with source/history, trust the newest request plus source/history.",
        "Do not mix identities across assistants, profiles, or users.",
        "",
        f"Current user message (highest priority): {current_message.strip() or '(not provided)'}",
        "",
        "Working room state (lower priority; may be stale):",
    ]
    if working:
        for k in ["current_topic_hint", "last_user_actor", "last_user_message", "last_assistant_reply"]:
            if working.get(k):
                lines.append(f"- {k}: {working[k]}")
    else:
        lines.append("- No prior working state recorded yet.")
    lines.append("")
    if include_history and not current_is_followup:
        lines.append("Recent room turns: omitted for a fresh topic or greeting.")
    elif include_history:
        lines.append(f"Recent room turns, oldest to newest, max {max_turns}:")
        if history:
            for r in history:
                tm = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(r.get("ts", 0) or 0)))
                role = r.get("role", "?")
                actor = r.get("actor", role)
                mid = r.get("message_id", 0)
                msg = _truncate(r.get("message", ""))
                lines.append(f"[{tm}] {role}/{actor}#{mid}: {msg}")
        else:
            lines.append("- No prior turns recorded yet.")
    else:
        lines.append("Recent room turns: omitted because Hermes resume/session history already replays this room.")
    # Preserve the bridge instructions, identity boundaries, working state, and
    # recent room turns at the front of the packet. Large local-memory
    # databases can produce a big memory packet; truncating from
    # the tail of the combined packet would drop the critical header and make
    # the model behave as if the bridge persona/context disappeared.
    base_packet = "\n".join(lines).strip()
    token_budget = max_tokens if max_tokens is not None else int(os.environ.get("TALK_CONTEXT_MAX_TOKENS", "9000"))
    finish = lambda text: bounded_text(text, MAX_PACKET_CHARS, token_budget)
    if user_id is None:
        memory_packet = build_local_memory_context(current_message or working.get("last_user_message", ""), token, namespace=namespace)
    else:
        memory_packet = build_local_memory_context(current_message or working.get("last_user_message", ""), token, namespace=namespace, user_id=user_id)
    if not memory_packet:
        return finish(base_packet)

    separator = "\n\nLOCAL MEMORY CONTEXT:\n"
    budget = MAX_PACKET_CHARS - len(base_packet) - len(separator)
    if budget <= 0:
        return finish(base_packet)
    if len(memory_packet) > budget:
        marker = "\n...[local memory context truncated]"
        memory_packet = (memory_packet[: max(0, budget - len(marker))].rstrip() + marker)[:budget]
    return finish((base_packet + separator + memory_packet).strip())


def _memory_enabled() -> bool:
    return os.environ.get("TALK_LOCAL_MEMORY_CONTEXT", "1").lower() in {"1", "true", "yes", "on"}


def _memory_retrieval_scope() -> str:
    """Return the long-term retrieval scope for Talk local memory.

    The default is room-scoped so vague follow-ups in one conversation do not
    pull raw indexed messages from another room in the same namespace. Set
    TALK_MEMORY_RETRIEVAL_SCOPE=workspace only for deliberate diagnostics or
    explicit cross-room lookup.
    """
    scope = os.environ.get("TALK_MEMORY_RETRIEVAL_SCOPE", "room").strip().lower()
    return "workspace" if scope in {"workspace", "global", "namespace", "all"} else "room"


def _memory_namespace(namespace: str | None = None, user_id: str | None = None) -> str:
    # Provider namespace is an exact identifier, not a display label.
    ns = namespace or os.environ.get("TALK_MEMORY_NAMESPACE") or os.environ.get("HERMES_PROFILE") or "default"
    return ns if user_id is None else "talk_user_v2_" + key(ns, user_id)


def _session_id(token, ns):
    return "talk_v2_" + key(ns) + "_" + key(token)


def _legacy_session_id(token):
    return "talk_" + (re.sub(r"[^A-Za-z0-9_.-]+", "_", token or "default")[:80] or "default")


def _memory_db_path() -> Path:
    raw = os.environ.get("TALK_MEMORY_DB_PATH")
    if raw:
        return Path(raw).expanduser()
    hermes_home = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()
    return hermes_home / "local-memory" / "memory.sqlite3"


def _safe_handle(text: str) -> str:
    handle = re.sub(r"[^a-z0-9_.-]+", "_", (text or "user").strip().lower())[:80]
    return handle or "user"


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _fts_query(query: str) -> str:
    tokens = re.findall(r"[\w]+", (query or "").lower())
    stopwords = {
        "a", "an", "and", "are", "as", "at", "be", "but", "by", "can", "could",
        "do", "does", "did", "for", "from", "get", "give", "go", "have", "how",
        "i", "if", "in", "into", "is", "it", "me", "my", "of", "on", "or", "our",
        "please", "see", "that", "the", "this", "to", "try", "up", "was", "we",
        "what", "when", "where", "who", "why", "with", "you", "your", "would", "will",
        "check", "reach", "show", "tell", "find", "about",
    }
    # Keep two-character identifiers (IP, AI, etc.) and single-term recall.
    # Word-only lowercase tokens cannot become FTS operators or syntax.
    terms = list(dict.fromkeys(t for t in tokens if len(t) > 1 and t not in stopwords))[:8]
    return " AND ".join(f'{t}*' for t in terms) if terms else '""'


def _memory_failure():
    logging.getLogger(__name__).warning('Local memory unavailable')
    if os.environ.get('TALK_MEMORY_REQUIRED', '0').lower() in {'1', 'true', 'yes', 'on'}:
        raise RequiredMemoryUnavailable('required_memory_unavailable') from None


def _db_connect() -> sqlite3.Connection | None:
    if not _memory_enabled():
        if os.environ.get('TALK_MEMORY_REQUIRED', '0').lower() in {'1', 'true', 'yes', 'on'}:
            _memory_failure()
        return None
    conn = None
    try:
        path = _memory_db_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn
    except (sqlite3.Error, OSError):
        # Optional recall only: never fall back to another profile or DB.
        if conn is not None:
            conn.close()
        _memory_failure()
        return None


def _init_memory_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, namespace TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, metadata TEXT DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS memories (id TEXT PRIMARY KEY, namespace TEXT NOT NULL, memory_type TEXT NOT NULL DEFAULT 'fact', content TEXT NOT NULL, source TEXT, confidence REAL NOT NULL DEFAULT 0.70, importance REAL NOT NULL DEFAULT 0.60, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, metadata TEXT DEFAULT '{}');
        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(id UNINDEXED, namespace UNINDEXED, memory_type UNINDEXED, content, source, tokenize = 'porter unicode61');
        CREATE TABLE IF NOT EXISTS review_queue (id TEXT PRIMARY KEY, namespace TEXT NOT NULL, proposed_type TEXT NOT NULL DEFAULT 'fact', content TEXT NOT NULL, evidence TEXT, status TEXT NOT NULL DEFAULT 'pending', confidence REAL NOT NULL DEFAULT 0.50, created_at TEXT NOT NULL, reviewed_at TEXT, metadata TEXT DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS peers (id TEXT PRIMARY KEY, namespace TEXT NOT NULL, handle TEXT, role TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, metadata TEXT DEFAULT '{}', UNIQUE(namespace, handle));
        CREATE TABLE IF NOT EXISTS memory_sessions (id TEXT PRIMARY KEY, namespace TEXT NOT NULL, title TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, metadata TEXT DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS messages (id TEXT PRIMARY KEY, namespace TEXT NOT NULL, session_id TEXT, peer_id TEXT, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL, metadata TEXT DEFAULT '{}');
        CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(id UNINDEXED, namespace UNINDEXED, session_id UNINDEXED, peer_id UNINDEXED, role UNINDEXED, content, tokenize = 'porter unicode61');
        CREATE TABLE IF NOT EXISTS conclusions (id TEXT PRIMARY KEY, namespace TEXT NOT NULL, session_id TEXT, peer_id TEXT, scope TEXT NOT NULL DEFAULT 'workspace', content TEXT NOT NULL, confidence REAL NOT NULL DEFAULT 0.70, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, metadata TEXT DEFAULT '{}');
        CREATE VIRTUAL TABLE IF NOT EXISTS conclusions_fts USING fts5(id UNINDEXED, namespace UNINDEXED, session_id UNINDEXED, peer_id UNINDEXED, scope UNINDEXED, content, tokenize = 'porter unicode61');
        CREATE TABLE IF NOT EXISTS representations (id TEXT PRIMARY KEY, namespace TEXT NOT NULL, peer_id TEXT, kind TEXT NOT NULL DEFAULT 'peer_context', content TEXT NOT NULL, source_count INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, metadata TEXT DEFAULT '{}', UNIQUE(namespace, peer_id, kind));
        """
    )



def sync_local_memory_message(token: str, role: str, actor: str, message: str, namespace: str | None = None, message_id: int = 0, user_id: str | None = None) -> None:
    if not (message or "").strip():
        return
    conn = _db_connect()
    if not conn:
        return
    try:
        ns = _memory_namespace(namespace, user_id)
        _init_memory_tables(conn)
        ts = _now_iso()
        session_id = _session_id(token, ns)
        conn.execute("BEGIN IMMEDIATE")
        handle = "talk_v2_" + key(actor or role)
        peer_id = "peer_v2_" + key(ns) + "_" + key(actor or role)
        msg_id = "msg_talk_v2_" + key(ns) + "_" + key(token, int(message_id), role) if message_id else "msg_talk_v2_" + key(ns) + "_" + uuid.uuid4().hex
        conn.execute("INSERT OR IGNORE INTO workspaces(id, namespace, created_at, updated_at, metadata) VALUES (?, ?, ?, ?, ?)", (f"ws_{ns}", ns, ts, ts, "{}"))
        conn.execute(
            "INSERT OR IGNORE INTO peers(id, namespace, handle, role, created_at, updated_at, metadata) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (peer_id, ns, handle, role, ts, ts, json.dumps({"actor": actor or role, "source": "talk_bridge"})),
        )
        conn.execute(
            "INSERT OR IGNORE INTO memory_sessions(id, namespace, title, created_at, updated_at, metadata) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, ns, f"Nextcloud Talk room {_safe_token(token)}", ts, ts, json.dumps({"token": _safe_token(token), "source": "talk_bridge"})),
        )
        clean_message = message.strip()
        conn.execute(
            "INSERT OR IGNORE INTO messages(id, namespace, session_id, peer_id, role, content, created_at, metadata) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (msg_id, ns, session_id, peer_id, role, clean_message, ts, json.dumps({"talk_message_id": int(message_id or 0), "source": "talk_bridge"})),
        )
        conn.execute(
            """INSERT INTO messages_fts(id, namespace, session_id, peer_id, role, content)
               SELECT id, namespace, session_id, peer_id, role, content FROM messages
               WHERE id = ? AND namespace = ? AND NOT EXISTS
               (SELECT 1 FROM messages_fts WHERE id = ? AND namespace = ?)""",
            (msg_id, ns, msg_id, ns),
        )
        conn.commit()
    except Exception:
        _memory_failure()
    finally:
        conn.close()


def _rows_to_lines(rows, label: str, field: str = "content", limit: int = 5) -> list[str]:
    lines = []
    seen = set()
    for row in rows[:limit]:
        identity = row["id"] if "id" in row.keys() else str(row)
        if identity in seen:
            continue
        seen.add(identity)
        try:
            text = _truncate(str(row[field]), 650).replace("\n", " ")
            lines.append(f"- {text}")
        except Exception:
            continue
    return [label, *lines] if lines else []


def build_local_memory_context(query: str, token: str = "", namespace: str | None = None, limit: int = 5, user_id: str | None = None) -> str:
    limit = min(20, max(0, int(limit)))
    if not (query or "").strip() or limit == 0:
        return ""
    conn = _db_connect()
    if not conn:
        return ""
    try:
        ns = _memory_namespace(namespace, user_id)
        _init_memory_tables(conn)
        ts = _now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO workspaces(id, namespace, created_at, updated_at, metadata) VALUES (?, ?, ?, ?, ?)",
            (f"ws_{ns}", ns, ts, ts, json.dumps({"source": "talk_context"})),
        )
        q = _fts_query(query)
        retrieval_scope = _memory_retrieval_scope()
        current_session_id = _session_id(token, ns) if token else ""
        legacy_session_id = _legacy_session_id(token) if user_id is None and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", token) else current_session_id
        room_scoped = retrieval_scope == "room" and bool(current_session_id)
        memory_rows = []
        conclusion_rows = []
        message_rows = []
        representation_rows = []
        try:
            memory_rows = conn.execute(
                """SELECT m.*, bm25(memories_fts) AS score FROM memories_fts JOIN memories m ON m.id = memories_fts.id AND m.namespace = memories_fts.namespace
                   WHERE memories_fts MATCH ? AND m.namespace = ? AND m.status = 'active'
                   ORDER BY score ASC, m.importance DESC LIMIT ?""",
                (q, ns, limit),
            ).fetchall()
        except Exception:
            try:
                memory_rows = conn.execute(
                    "SELECT * FROM memories WHERE namespace = ? AND status = 'active' AND content LIKE ? ORDER BY importance DESC, updated_at DESC LIMIT ?",
                    (ns, f"%{query}%", limit),
                ).fetchall()
            except Exception:
                memory_rows = []
        try:
            if room_scoped:
                conclusion_rows = conn.execute(
                    """SELECT c.*, bm25(conclusions_fts) AS score FROM conclusions_fts JOIN conclusions c ON c.id = conclusions_fts.id AND c.namespace = conclusions_fts.namespace
                       WHERE conclusions_fts MATCH ? AND c.namespace = ? AND c.status = 'active'
                         AND (c.session_id IN (?, ?) OR c.session_id IS NULL OR c.session_id = '')
                       ORDER BY score ASC, c.confidence DESC LIMIT ?""",
                    (q, ns, current_session_id, legacy_session_id, limit),
                ).fetchall()
            else:
                conclusion_rows = conn.execute(
                    """SELECT c.*, bm25(conclusions_fts) AS score FROM conclusions_fts JOIN conclusions c ON c.id = conclusions_fts.id AND c.namespace = conclusions_fts.namespace
                       WHERE conclusions_fts MATCH ? AND c.namespace = ? AND c.status = 'active'
                       ORDER BY score ASC, c.confidence DESC LIMIT ?""",
                    (q, ns, limit),
                ).fetchall()
        except Exception:
            conclusion_rows = []
        try:
            if room_scoped:
                message_rows = conn.execute(
                    """SELECT m.*, bm25(messages_fts) AS score FROM messages_fts JOIN messages m ON m.id = messages_fts.id AND m.namespace = messages_fts.namespace
                       WHERE messages_fts MATCH ? AND m.namespace = ? AND m.session_id IN (?, ?)
                       ORDER BY score ASC LIMIT ?""",
                    (q, ns, current_session_id, legacy_session_id, limit),
                ).fetchall()
            else:
                message_rows = conn.execute(
                    """SELECT m.*, bm25(messages_fts) AS score FROM messages_fts JOIN messages m ON m.id = messages_fts.id AND m.namespace = messages_fts.namespace
                       WHERE messages_fts MATCH ? AND m.namespace = ?
                       ORDER BY score ASC LIMIT ?""",
                    (q, ns, limit),
                ).fetchall()
        except Exception:
            message_rows = []
        # No unfiltered recent-message fallback: it would resurrect old tasks
        # even after a greeting. Follow-ups already have bounded room history.
        try:
            representation_rows = conn.execute(
                "SELECT * FROM representations WHERE namespace = ? ORDER BY updated_at DESC LIMIT 2",
                (ns,),
            ).fetchall()
        except Exception:
            representation_rows = []
        if _looks_like_new_topic_or_greeting(query):
            # Greetings should not resurrect earlier greetings or room tasks.
            message_rows = []
            conclusion_rows = []
        parts = [
            "LOCAL SQLITE MEMORY CONTEXT",
            f"Workspace/namespace: {ns}.",
            f"Retrieval scope: {retrieval_scope}." + (f" Current Talk session_id: {_legacy_session_id(token)}." if current_session_id else ""),
            "Durable memories and global representation cards may describe stable assistant-wide facts; raw indexed Talk messages are room-scoped by default.",
            "Use these as targeted long-term context; do not mix namespaces or treat raw messages as approved durable facts.",
        ]
        for block in (
            _rows_to_lines(representation_rows, "Representation cards:"),
            _rows_to_lines(conclusion_rows, "Relevant conclusions:"),
            _rows_to_lines(memory_rows, "Relevant durable memories:"),
            _rows_to_lines(message_rows, "Relevant indexed Talk/Hermes messages:"),
        ):
            if block:
                parts.extend(["", *block])
        return bounded_text("\n".join(parts), MAX_PACKET_CHARS, int(os.environ.get("TALK_CONTEXT_MAX_TOKENS", "9000"))) if len(parts) > 3 else ""
    except Exception:
        _memory_failure()
        return ""
    finally:
        conn.close()