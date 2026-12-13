# Security policy and deployment boundaries

Nextcloud Talk Hermes Bridge is an MIT-licensed, self-hosted AI integration
developed and maintained by MannIndustries.

## Reporting vulnerabilities

GitHub private vulnerability reporting is enabled for this repository. Use
[Report a vulnerability](https://github.com/robertlmann02/nextcloud-talk-hermes-bridge/security/advisories/new)
under the repository's Security tab to report a suspected vulnerability privately.
Include affected versions, impact, and sanitized reproduction steps. Share only
information needed to investigate; never include live credentials or unrelated
private records.

GitHub Issues is available for non-sensitive bug reports and support. Do not
publish exploits, credentials, private URLs, conversations, or unredacted logs
in an issue, pull request, attachment, or comment. If the private reporting form
is unavailable, open only a minimal issue asking maintainers to establish a
private route, without vulnerability details. There is no published security
email address or guaranteed response time. A reporting request does not
authorize testing anyone else's deployment.

## Version policy

Use the current source and review the changelog and deployment guidance before
upgrading. There is no guaranteed support window or commitment to backport fixes
to historical versions. A source version, container tag, and App Store listing
are separate distribution states; verify the artifact you actually install.

## Project identity

Maintained by MannIndustries, with Robert Mann's existing authorship and MIT
copyright preserved. This independent integration is not an official product of,
or endorsed by, Nextcloud, Nous Research, Honcho, or Plastic Labs. References to
upstream projects identify interoperability or attribution, not affiliation.

## Required controls

- TLS reverse proxy; limited service account; private config/state/backups. Never
  commit `.env`, databases, logs, OAuth caches, media, signing keys or real room IDs.
- Talk `/hook` uses Talk HMAC; `/deliver` uses an independent high-entropy bearer.
  Public AppAPI proxy routing does not authenticate callers. Mutating `/init` and
  `/enabled` require AppAPI lifecycle authentication. Verify authenticated lifecycle
  and unauthenticated rejection in staging. Keep health output minimal and nonsecret.
- New examples use `HERMES_YOLO=0` and `HERMES_ACCEPT_HOOKS=0`; explicit legacy
  values are preserved, not silently reset. Broad toolsets/YOLO/skill writing are
  for trusted authorized operators, not an open public bot.
- Text and reaction approvals must bind stable actor, room, run/action, expiry,
  and single use. Room membership alone cannot authorize a protected action;
  display names cannot authenticate an approval reply.
- Explicit room/user grants, bounded request bodies/rates/workers/output/deadlines,
  and separate profiles for distinct identities. Prompt restrictions are not
  enforcement; profiles are not filesystem or credential sandboxes. Use separate
  service identities for mutually untrusted privileged workloads. Operator policy
  cannot be widened by a model.
- Media downloads and SSH metadata search remain opt-in and rooted/bounded.
  Preserve origin, host-key, and path checks when diagnosing access failures.
- Conversation diagnostics default off (`TALK_LOG_CONVERSATIONS=0`); this does
  not disable queue/results, room history, local memory or native Hermes sessions.
  Protect metadata and opt-in content logs in the bridge state directory and
  review independent retention. See [operator policy](docs/operator-policy.md).
  Never expose raw prompts/stdout/env through health or metrics.

## Upgrade and release gates

See [upgrade guidance](docs/upgrade.md) for private staging and recovery,
power-loss limits, existing preference preservation and external-memory migration
boundaries. Reconcile ambiguous tool actions or outbound messages before retrying.
Historical App Store signatures do not cover modified files; sign final bytes
with authorized material and verify official integrity before submission.
See the [developer guide](docs/developer-guide.md#security-and-release-verification)
for integration testing and release verification.
