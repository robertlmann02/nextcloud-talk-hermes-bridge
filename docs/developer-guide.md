# Developer guide

[Back to README](../README.md) · [Contributing](../CONTRIBUTING.md) · [Architecture](architecture.md)

Nextcloud Talk Hermes Bridge is a self-hosted AI integration developed and
maintained by MannIndustries under the MIT license. This guide covers
implementation details for contributors and custom integrations; operator setup
is documented in [installation](installation.md) and [configuration](configuration.md).

The implementation notes below describe the default CLI-backed path unless stated
otherwise. For the experimental gateway-native path, start with
[native installation](native-installation.md) and [native feature status](native-feature-status.md).

## Context implementation

The context packet places task-priority instructions, assistant identity, and
room key before local memory. Large memory results are truncated to the remaining
packet budget. English word-boundary matching distinguishes follow-up terms
from substrings; `it` inside `website` does not count as a follow-up reference.
There is no device, person, business, or profile allowlist for topic matching.

Appending a fresh request clears the prior topic and assistant reply from working
state. Follow-up replay starts at the newest fresh request without deleting
archived history. An empty current message preserves existing context behavior.
`include_history=False` omits turn replay for resumed Hermes sessions but does
not override fresh-topic suppression of working state.

Local memory search removes English conversational stopwords and common lookup
scaffolding. Up to eight unique meaningful terms must co-occur using FTS prefix
`AND`, not broad `OR`. Single-term lookup and two-character identifiers such as
`IP` remain supported. Failed searches do not fall back to unrelated latest
messages. These heuristics are not semantic topic detection or access controls;
see [context isolation](context-isolation.md) for operator-visible behavior.

## Integration boundaries

The standard entrypoint uses the Hermes CLI subprocess transport. Included SDK
callback, clarification, and streaming modules are not selected by this path.
Public protected-action approvals use the CLI broker, not SDK callbacks.
Artifact publication has scope/ledger primitives and an opt-in runtime constructor
seam; the standard CLI does not configure artifact grants or a private client
factory. Custom integrations must implement and test their callers before
advertising these capabilities.

The public PDF path calls
`describe_talk_pdf_for_hermes(params, actor_user_id=actor_user_id)` with the derived
Nextcloud user ID, not a raw `users/...` actor string. The one-argument helper API
remains supported for custom integrations. Preserve authentication and admission
before media enrichment, and treat extracted text as untrusted data. See
[media backends](media-backends.md) for ownership, permissions, and backend limits.

Validated queue retention settings do not invoke runtime pruning. Programmatic
maintenance is separate, and removing receipts can remove inbound replay
protection. Do not advertise automatic expiry until the runtime integration is
implemented and tested; see [privacy](privacy.md#storage-inventory).

## Packaging boundaries

The App Store builder's explicit payload allowlist includes `appinfo`, `README.md`,
`CHANGELOG.md`, `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `EXAPP_SUBMISSION.md`,
and `docs`. It does not include community templates or `CODE_OF_CONDUCT.md`.
Links to excluded repository files are intended for source readers and may not
resolve in an extracted metadata-only package. Runtime code is supplied separately
by the AppAPI image. See [App Store packaging](../EXAPP_SUBMISSION.md) for build,
signing, integrity verification, and publication gates.

## Security and release verification

Use disposable `HOME`, `HERMES_HOME`, and `TMPDIR`, fake Hermes executables, and no
live credentials for unit and fixture tests. Run the combined security, queue,
client, and integration suites before release; a standalone helper test does not
prove its callers enforce the same boundary. Include negative authentication,
approval-binding, interrupted-work, and rollback tests. Preserve origin, host-key,
and path enforcement rather than weakening it for fixtures.

CI has read-only repository permissions and no automatic release workflow.
Passing synthetic tests does not verify a real Talk server, provider, scheduled
job, or AppAPI installation. Record exactly which checks ran and verify live
acceptance separately. Package hash coverage is not certificate trust or
cryptographic signature verification. Never replace historical published
artifacts to conceal a changed payload.
