# 1.1.0 engineering candidate — not a stable release

This branch is an integration candidate. It is not an instruction to replace a
custom production bridge, merge the branch, publish a signed release, or enable
new tool permissions.

## Verification recorded for this tree

- Combined offline suite: 474 tests run, OK, 4 skipped, CPython 3.14 ARM64.
- Controlled HTTP/DAV, subprocess, approval/callback, queue recovery and receipt
  tests are fixtures, not live Nextcloud/provider acceptance.
- Native cancellation remains unconfirmed when the CLI cannot prove settlement.
  Jobs requiring review persistently fence their room until explicit local
  operator reconciliation; other rooms can continue.
- Per-user bridge context is not native or OS isolation. Secure native profile
  sharing requires explicit operator trust; see [operator policy](operator-policy.md).

## Still required before a general production release

- Complete and verify custom-deployment adapters without dropping private
  routing, notes, specialist behavior, media, identity, memory or scheduling.
- Wire optional native SDK execution explicitly and preserve the selected
  deployment's approved identity/memory behavior. A callback broker and tested
  SDK modules alone are not a complete public transport-selection feature.
- Finish top-level artifact configuration/final-reply integration. Runtime
  artifact primitives and tests do not automatically enable exports.
- Review remaining broad lint/security leads. The prior packaging audit reported
  141 broad Ruff findings and 11 medium/26 low Bandit findings. Fatal syntax and
  high-severity gates passed; that is not a claim these remaining findings were
  resolved or all false positives.
- Run final architecture/provider/live canaries and image/OS vulnerability,
  history-secret and complete workflow/Docker lint gates where available.
- Build and verify signatures against final bytes before any signed App Store
  release. Existing historical signatures are not candidate signatures.

Use app-specific versioned staging, protected backups and a tested rollback.
Check actual interpreter/SQLite versions rather than trusting an existing running
process: its executable can have been replaced or deleted since startup.
