# Security policy and deployment boundaries

MannIndustries Hermes Talk Bridge is MIT-licensed. Candidate versions are not a
promise of production readiness or a substitute for staging acceptance.

Do not report exploitable details, tokens or private transcripts in public issues.
Use the repository's private vulnerability-reporting channel if available; if not,
request a private maintainer contact without publishing the exploit or credentials.
No response SLA or supported-version promise is asserted here.

## Required controls

- TLS reverse proxy; limited service account; private config/state/backups. Never
  commit `.env`, databases, logs, OAuth caches, media, signing keys or real room IDs.
- Talk `/hook` uses Talk HMAC; `/deliver` uses an independent high-entropy bearer.
  Public AppAPI proxy routing does not authenticate callers. Mutating `/init` and
  `/enabled` must verify the actual AppAPI credential contract before any change.
  Keep health output minimal and nonsecret. Test rejection and legitimate staging
  lifecycle together; do not substitute a made-up authentication header.
- New examples use `HERMES_YOLO=0` and `HERMES_ACCEPT_HOOKS=0`; explicit legacy
  values are preserved, not silently reset. Broad toolsets/YOLO/skill writing are
  for trusted authorized operators, not an open public bot.
- Bind approvals equally for text and reactions to stable actor, room, run/action,
  expiry and single use. The old room-only text path is not safe for untrusted
  room participants. Approval replies must never be inferred from display names.
- Explicit room/user grants, bounded request bodies/rates/workers/output/deadlines,
  and separate profiles for untrusted identities. Prompt restrictions are not
  enforcement or a filesystem sandbox. Operator policy cannot be widened by a model.
- Media downloads and SSH metadata search remain opt-in and rooted/bounded.
  Do not relax origin/host-key/path checks just to make a fixture succeed.
- Conversation diagnostics default off (`TALK_LOG_CONVERSATIONS=0`); this does
  not disable queue/results, room history, local memory or native Hermes sessions.
  Protect metadata and opt-in content logs in the bridge state directory and
  review independent retention. See [operator policy](docs/operator-policy.md).
  Never expose raw prompts/stdout/env through health/metrics. Standalone logging
  helpers do not prove every caller is safe.

## Upgrade and release gates

See docs/upgrade.md for tested private staging and recovery, power-loss limits,
existing preference preservation and external-memory migration boundaries.
Security/queue/client modules require combined integration tests before release.
No automatic repetition of ambiguous tool actions or outbound messages is safe.
No candidate App Store signature exists merely because an old signature is tracked:
re-sign final bytes with authorized material and verify official integrity before
submission. CI has read-only repository permissions and no auto-release workflow.
