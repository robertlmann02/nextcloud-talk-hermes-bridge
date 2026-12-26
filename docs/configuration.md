# Configuration

[Back to README](../README.md) · [Operator policy](operator-policy.md) · [Privacy](privacy.md)

This administrator reference covers the default CLI-backed bridge. The experimental
gateway-native adapter uses an operator-owned configuration map and has different
requirements and defaults; see [native installation](native-installation.md).

The bridge reads process environment variables at startup. It does not parse `.env` itself. Use a protected service environment file or export settings before running the CLI. Never overwrite an existing `.env` with an example during an upgrade. Quote whitespace and JSON if a file is also loaded by a shell.

## Connection and identity

| Setting | Default / purpose |
| --- | --- |
| `NEXTCLOUD_URL` | Set explicitly to the Nextcloud base URL, including any installation subpath. |
| `TALK_BRIDGE_BIND` | Set `127.0.0.1` for a host reverse proxy; runtime fallback is `APP_HOST` or `0.0.0.0`. Docker sets `0.0.0.0` internally. |
| `TALK_BRIDGE_PORT` | `8788`, with `APP_PORT` fallback. |
| `TALK_BOT_SECRET` | Manual Talk registration secret; generated AppAPI registration takes precedence. |
| `TALK_DELIVER_SECRET` | Separate bearer secret for `/deliver`; legacy alias `HERMES_TALK_DELIVER_SECRET` is also accepted. With neither configured, delivery is rejected. |
| `TALK_ADMIN_SECRET` | Separate bearer secret for `/metrics` and `/diagnostics`. |
| `TALK_BOT_ROUTE` | AppAPI registration route, default `/hook`. The HTTP receiver currently accepts `/hook`; retain that route. |
| `TALK_BOT_NAME` | Defaults to `ASSISTANT_NAME`. |
| `ASSISTANT_NAME` | Bot persona name; an example is `HermesTalkAssistant`. |
| `ASSISTANT_ROLE` | Prompt persona, not an access-control policy. |

Use a distinct secret for every purpose. AppAPI additionally supplies deployment identity and `APP_SECRET`; it authenticates lifecycle mutations independently of Talk webhook signing. The legacy Talk-secret fallback also accepts `APP_SECRET` when no generated or explicit bot secret exists; configure `TALK_BOT_SECRET` for manual registration rather than relying on that credential reuse.

## Hermes execution

| Setting | Default / purpose |
| --- | --- |
| `HERMES_BIN` | `hermes`; use an absolute executable path for services. |
| `HERMES_PROFILE` | `default`; must already be configured for the intended model and accounts. |
| `HERMES_HOME_DIR` | Service user's home; becomes the subprocess HOME and working directory. Not the same as `HERMES_HOME`. |
| `HERMES_TOOLSETS` | `web,vision`; operator ceiling, narrowed by room/user grants. |
| `HERMES_SKILLS` | Empty; comma-separated installed skill names, such as `document-processing,system-monitoring` if those skills are installed and approved. |
| `HERMES_MAX_TURNS` | `90`; independent of wall-clock timeout. |
| `HERMES_YOLO` | `0`; enabling it does not override active bridge approvals. |
| `HERMES_ACCEPT_HOOKS` | `0`; do not enable unreviewed hooks. |
| `TALK_BRIDGE_SKILL_STATUS` | `1`; asks Hermes to describe skill changes in its final answer. |
| `TALK_PERSONA_SYSTEM_PROMPT` | `1`; passes stable persona through `HERMES_EPHEMERAL_SYSTEM_PROMPT`. Requires compatible Hermes support. `0` embeds it in user prompts. |

The CLI receives prompts through owner-private query files rather than prompt text in argv. Public transport uses one-shot/quiet mode and `--source tool`. `HERMES_SOURCE` is a descriptive bridge identity, not a way to grant permissions or select arbitrary native session-source values. Inspect the selected Hermes CLI's help before deployment; unsupported flags fail rather than falling back to an insecure invocation.

## Admission and approvals

Secure mode, exact user/room allowlists, and `TALK_USER_ISOLATION=1` are defaults. Configure `TALK_AUTHORIZED_USERS`, `TALK_ALLOWED_ROOMS`, optional administrator/deny lists, and operator-owned `TALK_POLICY_ROUTES` / `TALK_POLICY_USERS`. See [operator policy](operator-policy.md) for the JSON schema and profile-sharing restrictions.

`TALK_APPROVAL_PROMPTS=1` enables CLI protected-action prompts. `TALK_APPROVAL_TIMEOUT=300` sets the decision deadline in seconds; expiry denies. Persistent decisions are disabled by default in secure mode; `TALK_ALLOW_PERSISTENT_APPROVALS=1` permits only choices also offered by Hermes. Follow the posted card's explicit request ID. See [events and approval controls](talk-events.md).

`TALK_RECEIVED_REACTION` is optional; the example file uses 👀. Failure to add it does not stop the task. `TALK_EVENT_NOTIFICATIONS=0` suppresses deterministic reaction/participant notices by default.

## Queue and resource limits

| Setting | Default | Purpose |
| --- | --- | --- |
| `TALK_WORKERS` | `2` | Worker-pool ceiling, 1–32; actual pool size also respects `TALK_MAX_CONCURRENT_JOBS`. |
| `TALK_MAX_CONCURRENT_JOBS` | Worker count | Global running-job limit, at most worker count. |
| `TALK_MAX_PENDING_JOBS` | `128` | Pending-work ceiling. |
| `TALK_ORDER_PER_ROOM` | `1` | Validated setting; current queue claim behavior serializes each room. |
| `TALK_MAX_REQUEST_BYTES` | `1048576` | HTTP request body limit. |
| `TALK_HTTP_MAX_CONNECTIONS` | `16` | Bounded accepted connections. |
| `TALK_HTTP_TIMEOUT` | `15` | HTTP socket timeout, seconds. |
| `TALK_RATE_LIMIT_PER_MINUTE` | `60` | Peer-address admission rate; review proxy topology. |
| `TALK_OUTPUT_MAX_CHARS` | `262144` | Bounded transport capture setting; byte-oriented output tails. Long replies are sent in order in messages of up to 32,000 characters. This does not restore output already discarded by the capture limit. |
| `TALK_BRIDGE_SOFT_TIMEOUT` | `180` | First background notice, seconds. |
| `TALK_BRIDGE_HARD_TIMEOUT` | `86400` | Request ceiling, seconds. |
| `TALK_PROGRESS_NOTICES` | `1` | CLI elapsed-time notices only. Disable with `0` without changing deadlines. |
| `TALK_PROCESSING_REACTIONS` | `0` | Standard bridge processing and completion reactions. Enabled in the example. |
| `TALK_BRIDGE_BACKGROUND_HEARTBEAT` | `180` | Subsequent progress interval, seconds. |

Provider, tool, inactivity, and delegation limits remain independent. A long request ceiling does not extend an approval deadline. Cancellation requests stop local CLI execution but may not settle accepted gateway/tool work; jobs can require operator review and retain their room fence.

## Storage and context

`APP_PERSISTENT_STORAGE` takes precedence over `TALK_BRIDGE_STATE_DIR`; otherwise state defaults to `~/.local/state/nextcloud-talk-hermes-bridge`. `TALK_QUEUE_DB` overrides the default `bridge.sqlite3` within that state directory. Use a dedicated, owner-private location, not a shared temporary directory.

| Setting | Default / purpose |
| --- | --- |
| `TALK_CONTEXT_DIR` | `~/.local/share/nextcloud-talk-context/<app-name>`; Talk JSONL history and working state. |
| `TALK_CONTEXT_RETENTION_TURNS` | `0`; no automatic history trimming. Positive values opt into tail retention on new writes. |
| `TALK_CONTEXT_INCLUDE_HISTORY` | Enabled for fresh one-shot calls, disabled when a resume session is configured. Explicit `1`/`0` overrides it. |
| `TALK_HERMES_RESUME_SESSION` | Optional native resume ID; also accepts `HERMES_RESUME_SESSION` or `HERMES_SESSION_ID`. Do not share a session across untrusted users. |
| `TALK_LOCAL_MEMORY_CONTEXT` | `1`; compatible SQLite message indexing and retrieval. `0` stops this bridge memory path, not other stores. |
| `TALK_MEMORY_REQUIRED` | `0` by default. Set to `1` to stop a standard model request before execution if local memory is disabled or cannot initialize. Check `/jobs` for failure. Confirmed replies are never resent after a memory write failure. |
| `TALK_MEMORY_NAMESPACE` | `HERMES_PROFILE`, otherwise `default`; user isolation derives separate namespace keys. |
| `TALK_MEMORY_DB_PATH` | `$HERMES_HOME/local-memory/memory.sqlite3`, or `~/.hermes/local-memory/memory.sqlite3` if `HERMES_HOME` is unset. |
| `TALK_MEMORY_RETRIEVAL_SCOPE` | `room`; `workspace` deliberately broadens raw retrieval within the namespace. |
| `TALK_LOG_CONVERSATIONS` | `0`; opt-in sensitive content diagnostics, independent of persistence. |
| `TALK_LOG_MAX_BYTES` / `TALK_LOG_BACKUP_COUNT` | `5242880` / `3`; diagnostic log rotation. |

The validated `TALK_RESULT_RETENTION_HOURS` and `TALK_RECEIPT_RETENTION_DAYS` settings are not connected to automatic runtime pruning. Do not rely on their numeric defaults as deletion guarantees. See [privacy](privacy.md) for the complete inventory, retention limits, and removal workflow.

## Optional media and search

[Media backends](media-backends.md) documents local mounts, image/audio/PDF limits, trusted URL downloads, and SSH filename search. `NEXTCLOUD_AI_CONTEXT=0` disables candidate metadata lookup by default; enabling it does not enable unrestricted document access. Credential scope and backend roots must match the audience of every permitted room.
