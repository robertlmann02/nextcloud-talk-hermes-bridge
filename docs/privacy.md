# Privacy and data handling

[Back to README](../README.md) · [Operator policy](operator-policy.md) · [Security](../SECURITY.md)

Nextcloud Talk Hermes Bridge is a self-hosted integration developed and maintained by MannIndustries. This guide describes application behavior, not a hosted-service privacy policy or a promise about an operator's deployment. The deployment operator controls accounts, infrastructure, providers, access, backups, and retention. Inform room participants about the actual configuration before enabling the bot.

## What is processed

For room participants, this section and the data-flow summary explain what may
leave Talk. The storage inventory and removal workflow are for deployment operators.
Most inventory paths below describe the default CLI-backed bridge. The experimental
native gateway adapter uses its own configuration map and Hermes-owned execution;
operators must also inventory that gateway's stores. Do not assume both modes
produce the same history, media caches, or query scratch files. See
[native installation](native-installation.md) and [native feature status](native-feature-status.md).

Authorized Talk events can contain message text, stable actor and room IDs, display names, message IDs, quoted parent/thread data, attachment metadata, and download references. Supported media paths can add image copies, audio transcripts, or extracted PDF text. Replies, approval prompts, job status, and scheduled reports are posted to Talk.

The bridge builds a bounded prompt using the current task, identities, permitted context, optional memory, and configured file-search metadata. It invokes the selected Hermes profile, which may use models, tools, credentials, and native session history configured outside this package. Documents, quoted text, and model output are untrusted data, not permission grants.

## Data flows and external providers

- **Nextcloud:** receives signed replies and holds its own messages, uploads, account data, logs, and backups.
- **Bridge host:** receives webhook bodies and stores queue/history/context and optional caches or memory described below.
- **Hermes:** receives the constructed prompt and may persist sessions, memory, tool results, and diagnostics according to its configuration.
- **Models and tools:** may receive prompt text, retrieved local memory, file metadata, extracted text, images, transcripts, or tool-specific queries. Web search, remote vision, connected accounts, and external model APIs can transmit data beyond both hosts.
- **Optional backends:** OCS file search sends the query to Nextcloud; SSH search sends a literal filename query to the configured host. Trusted-origin download requests expose ordinary network metadata and the requested URL to that origin.

SQLite storage and local whisper.cpp transcription do not themselves require a cloud memory/transcription service. Their output can still reach an external model or tool through Hermes. “Self-hosted,” “private profile,” and “local memory” therefore do not mean fully local processing. Review every model/tool provider's handling and retention separately. The bridge does not require a maintainer-operated relay for normal webhook/model delivery.

## Storage inventory

Defaults refer to the bridge service's environment and home directory. Docker supplies different explicit paths. Inventory the actual settings rather than assuming a source checkout or profile path is the running deployment.

| Store | Content and location | Retention behavior |
| --- | --- | --- |
| Bridge queue | `TALK_QUEUE_DB`, default `bridge.sqlite3` under the state directory. Jobs retain normalized events/source payloads, IDs, states, results/errors, and replay protection. Delivery ledger retains IDs, payload digests, state, and receipt metadata, not the full delivery descriptor. | No automatic pruning in the public runtime; retained until operator maintenance. |
| AppAPI registration | `talk-bot-registration.json` in the state directory; bot ID, route, and generated signing secret. | Retained for operation. Successful remote unregistration or not-found triggers local removal; verify removal if filesystem errors occur. Failed remote unregistration retains state. Backups can retain it. |
| Talk history | JSONL turns, scoped filenames, working-state JSON, locks/reset markers under `TALK_CONTEXT_DIR`, default `~/.local/share/nextcloud-talk-context/<app-name>`. | Archived turns are not bounded by prompt size. `TALK_CONTEXT_RETENTION_TURNS=0` retains history; a positive value trims on subsequent appends. Legacy history is preserved separately. |
| Compatible SQLite memory | `TALK_MEMORY_DB_PATH`, else `$HERMES_HOME/local-memory/memory.sqlite3`, or `~/.hermes/local-memory/memory.sqlite3`. Messages and FTS indexes, peers/sessions, and compatible durable memories/cards/conclusions. | No automatic deletion horizon supplied by this integration. |
| Metadata diagnostics | State `logs/bridge.jsonl`, or explicit `TALK_BRIDGE_LOG`. Static diagnostic events and approved metadata fields rather than raw conversation text. | Rotating files: default 5 MiB per file, 3 backups. Rotation is size-based, not a time guarantee. |
| Opt-in content diagnostics | State `private-content-logs/private-content.jsonl` when `TALK_LOG_CONVERSATIONS=1`. May include message excerpts, identifiers, paths, and error details. | Same configurable rotation defaults; redaction cannot recognize every secret. |
| Query scratch | Owner-private `hermes-query-*.txt` under state `scratch/`; contains the model prompt while launching CLI work. | Removed in normal subprocess cleanup; abrupt process/host failure can leave files. |
| Media/document caches | Image copies, downloaded media, converted audio, PDF copies and extraction intermediates. `TALK_MEDIA_CACHE_DIR` defaults to `~/.cache/talk-media-vision` for images; audio can use `~/.cache/talk-media`; PDFs use `TALK_DOCUMENT_CACHE_DIR` or `~/.cache/talk-documents`; local voice copies/conversions also use `talk-voice-*` directories under Python temporary storage (`TMPDIR` when configured). | Some intermediates are cleaned, but caches can persist for Hermes access. No universal automatic expiry. |
| Native Hermes and external systems | Profile/session databases, memory files, tool artifacts, provider records, service-manager/reverse-proxy logs, Nextcloud storage, backups/snapshots. | Independently managed; not erased by bridge reset or log rotation. |

State directory precedence is `APP_PERSISTENT_STORAGE`, then `TALK_BRIDGE_STATE_DIR`, then `~/.local/state/nextcloud-talk-hermes-bridge`. SQLite WAL/SHM sidecars can also contain operational or conversation data; include them in access and lifecycle planning.

**`TALK_LOG_CONVERSATIONS=0` does not disable queue payloads, history, memory, caches, native sessions, or external provider persistence.** The validated `TALK_RESULT_RETENTION_HOURS` and `TALK_RECEIPT_RETENTION_DAYS` settings are not connected to runtime pruning. Do not treat their defaults as automatic expiry. The queue's programmatic pruning API is a separate maintenance facility; removing receipts also removes inbound replay protection, while delivery digests can remain.

## Access and isolation limits

Secure mode requires exact stable user and room grants. Global, room, and user tool restrictions intersect; explicit denies take precedence. Bridge user isolation changes history/memory keys and job authorization. Default raw memory retrieval is room-scoped; namespace-wide durable records and representation cards may still be included. Workspace retrieval deliberately broadens raw-message visibility within a namespace.

These controls do not encrypt storage, sandbox a decoder/model/tool, or isolate OS credentials. Secure native execution refuses an explicitly shared profile across authorized actors unless the operator attests trusted sharing. Separate profiles still share the service user's filesystem/process authority unless isolated externally. Use separate service identities, homes, credentials, restricted mounts, and network controls for mutually untrusted privileged workloads.

Room access matters independently of bot admission: other room readers can see replies, quoted data, approvals, and scheduled reports. OCS search uses its configured account, not each Talk user's ACL context. SSH search uses administrator-selected roots, not per-user Nextcloud ACLs. A displayed name does not authenticate a user. See [operator policy](operator-policy.md) and [media backends](media-backends.md).

## Retention and removal

There is no single “delete everything” command. `/reset` or `/new` removes current scoped bridge history/working-state files, then the command exchange may create new turns. It does not remove legacy archives, queue records, durable SQLite memory, native Hermes history/resumed sessions, Nextcloud messages/uploads, external provider records, or backups. Fresh-topic suppression changes what enters a prompt; it does not erase stored history.

For an access/export/removal request, contact the deployment operator rather than posting private records in a public issue. A practical operator workflow is:

1. Identify the actor, room, namespace, profile, service identity, and actual storage/provider locations through an authenticated private channel.
2. Quiesce affected work with approval. Preserve records needed to reconcile running/ambiguous jobs; do not remove replay protection or retry external actions blindly.
3. Export only authorized records to private storage. Use SQLite's backup API for live databases, not an ordinary copy of a WAL database. Shared memory databases may contain other users' data.
4. Use reviewed, store-specific deletion procedures, including relevant indexes, sidecars, caches, logs, snapshots, and upstream/provider controls. This package does not supply a general selective-erasure CLI; do not delete an entire shared database to remove one user's data.
5. Verify affected scopes privately, document exceptions/backups and their expiry, and restore service only after authorization.

Filesystem deletion is not secure physical erasure and cannot recall already transmitted content. Turning memory or logging off stops that configured path going forward; it does not delete existing data. Keep documented retention schedules, encrypted backups where appropriate, owner-private directories/files, and narrowly scoped support exports. Never commit `.env`, conversation stores, cache files, database snapshots, or raw diagnostics.
