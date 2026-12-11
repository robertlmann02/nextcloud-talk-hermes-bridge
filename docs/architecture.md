# Architecture

```mermaid
flowchart LR
  T[Nextcloud Talk] -->|signed webhook| H[HTTP boundary]
  A[AppAPI] -->|authenticated lifecycle| H
  C[Native Hermes cron plugin] -->|separate bearer /deliver| H
  H --> P[Actor and room policy]
  P --> Q[Bridge-owned durable queue]
  Q --> W[Bounded workers]
  W --> X[Hermes subprocess client]
  X --> R[Selected Hermes profile and tools]
  W <--> M[Scoped context and compatible external memory]
  W --> D[Signed replies and delivery receipts]
  D --> T
```

`bridge.py` is the public entrypoint and orchestration compatibility layer.
Focused modules cover security/permissions, approvals, events, queue/database,
subprocess transport and context. Signed messaging, context, media, reaction
approvals, lifecycle and native cron delivery remain supported. Test caller wiring
and error paths together when adapting the bridge to a custom deployment.

The durable queue must atomically deduplicate and enqueue, bound global workers
and preserve per-room order. Previously running ambiguous/non-idempotent work
must become terminal needs-review/interrupted after a crash, not automatically
rerun. Queued-but-not-started work may resume. Outbound ambiguous delivery needs
operator reconciliation rather than blind repost. Confirm final integrated APIs
and settings before deployment; this documentation does not invent env names for
unwired modules.

Stable authenticated actor IDs drive policy; display names and model-generated
profile/tool choices do not confer permissions. A single-user install can use one
private profile. Multi-user production should explicitly narrow user/room grants,
resource limits and profile routes. Optional user-level context isolation is not
an OS sandbox: separate privileged native profiles/processes and credentials for
mutually untrusted subjects. Workspace-wide retrieval is an explicit trust choice.

Operator-owned `TALK_POLICY_USERS` and room JSON routes intersect tool grants
with the global ceiling; optional user profile selection fails closed on a
conflicting explicit room profile. Deny overrides admin. See
[policy and private logging](operator-policy.md) for the exact schema and storage
boundaries. Native SDK callback modules are opt-in implementation seams, not
public bridge wiring or end-to-end callback verification.

Bridge state/history and external Hermes/local memory stores have different
ownership and migration boundaries. See [upgrade](upgrade.md). Prompts/context
are untrusted input, not authorization. Subprocess output must be continuously
drained and retained within bounds while approvals, deadlines and cancellation
remain active. No module should need to start a real gateway during unit tests.

## Evidence labels

- **Implemented:** inspected source exists, not necessarily integrated.
- **Tested:** exact executed test/transport fixture evidence, not live service proof.
- **Deployed:** separately approved target files/service actually changed.
- **Live verified:** real authenticated Talk/Hermes/memory/scheduling/media behavior
  and destination receipt verified on that deployment.

Packaging, installation, live deployment and App Store signing are separate
verification steps.
