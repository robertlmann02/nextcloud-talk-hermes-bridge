# Architecture

[Back to README](../README.md) · [Configuration](configuration.md) · [Privacy](privacy.md)

## Request and delivery paths

Developer overview of the default CLI-backed bridge. The experimental gateway-native
adapter is a separate execution path, not an automatic replacement for this flow;
see [native installation](native-installation.md) and [native feature status](native-feature-status.md).

```mermaid
flowchart LR
    Talk[Nextcloud Talk] -->|Signed webhook| HTTP[Bounded HTTP server]
    AppAPI[Nextcloud AppAPI] -->|Authenticated lifecycle| HTTP
    Scheduler[Trusted scheduler or cron plugin] -->|Delivery bearer| HTTP
    HTTP --> Policy[Stable actor and room policy]
    Policy --> Queue[SQLite durable queue]
    Queue --> Workers[Bounded workers]
    Workers <--> Context[Scoped Talk context and compatible memory]
    Workers --> CLI[Hermes CLI subprocess]
    CLI --> Profile[Operator-provisioned profile and tools]
    Workers --> Signed[Signed replies and delivery ledger]
    HTTP -->|Authorized proactive delivery| Signed
    Signed --> Talk
```

`bridge.py` is the public entrypoint and orchestration adapter. `server.py` and `security.py` bound intake and authenticate requests; `events.py` handles stable identities and event keys; `permissions.py` enforces operator policy; `runtime.py` coordinates queueing, approvals, execution, and delivery. `job_queue.py` and `database.py` own bridge SQLite state. `talk_context.py` and `context_store.py` manage conversation history and compatible memory integration. Media helpers resolve permitted inputs before constructing model context.

## Execution and recovery

Signed inbound messages are admitted using stable actor and room IDs, then atomically deduplicated and queued. Fixed workers bound concurrent work and serialize each room. Admission policy is checked again before execution. Status and approval controls do not need to wait behind the model job they control.

The public model path uses `HermesClient` and a private query file with one-shot/quiet CLI flags, selected profile, and effective toolsets. Standard output/error are drained with bounded retained tails. Soft deadlines trigger Talk notices; hard deadlines and cancellation request native interruption and eventually stop the local process group.

Stopping a CLI process is not proof that gateway-owned work or an external action stopped. Such jobs remain uncertain/needs-review and retain the room execution fence until reconciled. On restart, queued work can resume; previously running work is not blindly rerun. Delivery reservations distinguish sent, pending, and ambiguous outcomes. A caller-supplied stable delivery ID supports duplicate detection; the system cannot guarantee exactly-once effects in arbitrary external tools.

## Policy and storage boundaries

User and room grants narrow the global tool ceiling. A model, display name, or incoming prompt cannot select permissions. Explicit user/room profile conflicts fail closed; the bridge does not create native profiles automatically. Default user isolation scopes bridge history and memory keys, not OS authority. Separate profiles and namespaces are not credential or process sandboxes. See [operator policy](operator-policy.md).

Bridge queue/state, Talk JSONL context, compatible SQLite memory, and native Hermes/provider stores have separate ownership and retention. Bridge migrations affect the bridge database only; backups and upgrades must preserve the other stores independently. See [privacy](privacy.md) and [upgrade](upgrade.md).

## Optional integration boundaries

- The bundled native `nextcloud_talk` cron plugin delivers through `/deliver`; it requires a separately configured and admitted Hermes installation.
- SDK subprocess/callback and clarification modules are available for custom integrations but are not selected by the public CLI path. Their presence does not imply native SDK streaming, clarification, or callback approvals are enabled end to end.
- Artifact publication has scope/ledger primitives and an opt-in runtime constructor seam. The standard CLI does not configure artifact grants or a private client factory; generated-file upload is not a default feature.
- Media access depends on explicit filesystem/network permissions and installed decoders. A filename alone is not proof that contents were read.

Unit/fixture tests can verify protocol and recovery behavior without a model or production gateway. Live Talk, provider, cron, and media acceptance must be performed separately against the intended deployment.
