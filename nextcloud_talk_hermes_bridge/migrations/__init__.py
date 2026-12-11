"""Bridge-owned schema migrations, embedded to survive wheel installation."""

APPLICATION_ID = 0x54424A51  # TBJQ; reject databases owned by memory providers.
SCHEMA_VERSION = 1

MIGRATIONS = {
    1: (
        """CREATE TABLE queue_settings (
            singleton INTEGER PRIMARY KEY CHECK(singleton=1),
            max_pending INTEGER NOT NULL CHECK(max_pending>0),
            max_running INTEGER NOT NULL CHECK(max_running>0))""",
        """CREATE TABLE jobs (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            id TEXT NOT NULL UNIQUE,
            event_digest TEXT NOT NULL UNIQUE,
            room_id TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            payload TEXT,
            state TEXT NOT NULL CHECK(state IN
                ('queued','running','succeeded','failed','cancelled','interrupted')),
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            available_at REAL NOT NULL,
            started_at REAL,
            finished_at REAL,
            worker_id TEXT,
            cancel_requested INTEGER NOT NULL DEFAULT 0 CHECK(cancel_requested IN (0,1)),
            idempotent INTEGER NOT NULL DEFAULT 0 CHECK(idempotent IN (0,1)),
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 1 CHECK(max_attempts BETWEEN 1 AND 100),
            result TEXT,
            error TEXT,
            needs_review INTEGER NOT NULL DEFAULT 0 CHECK(needs_review IN (0,1)))""",
        "CREATE INDEX jobs_schedule ON jobs(state, available_at, sequence)",
        "CREATE INDEX jobs_room_order ON jobs(room_id, sequence, state)",
        """CREATE UNIQUE INDEX jobs_one_running_per_room ON jobs(room_id)
            WHERE state='running'""",
        """CREATE TABLE deliveries (
            id TEXT PRIMARY KEY,
            job_id TEXT REFERENCES jobs(id) ON DELETE SET NULL,
            payload_digest TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('pending','sent','ambiguous')),
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            remote_id TEXT)""",
        "CREATE INDEX deliveries_job ON deliveries(job_id)",
    ),
}
