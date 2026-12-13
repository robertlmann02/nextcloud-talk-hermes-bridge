# Troubleshooting

[Back to README](../README.md) · [Installation](installation.md) · [Configuration](configuration.md)

Room users: check the current approval card or permitted `/job JOB_ID` status,
then contact the deployment operator for service, access, or removal requests.
Do not post room contents or credentials in a public support report.

The checks below are for administrators of the default CLI-backed bridge. For
the experimental native adapter, start with its [dependency diagnostic and configuration](native-installation.md)
and [feature status](native-feature-status.md).

Start with versions, the selected executable/profile, and sanitized HTTP/job state. Use private operator diagnostics; never attach environment files, conversation databases, media caches, or raw provider output to a public issue. See [support guidance](../CONTRIBUTING.md#discuss-a-change) and [security reporting](../SECURITY.md).

## Bridge will not start

- Check Python 3.11+, the intended virtual environment, and package installation.
- Validate environment values and actual filesystem ownership. Paths copied from examples must be replaced.
- The bridge does not load `.env` automatically. Use the service EnvironmentFile or shell-compatible exports. Unquoted spaces/JSON can break shell sourcing.
- Only one runtime can own a queue database. A lock conflict can mean the intended instance is already running; do not delete the lock or attach a second worker service blindly.
- For systemd, review the unit's working directory, interpreter, environment file, and limited service identity. Do not loosen permissions across a shared home directory.

## Health succeeds but no answer arrives

`/health` and `/heartbeat` report HTTP health; `/ready` reports runtime presence. None proves model credentials, bot membership, media access, or successful reply delivery.

1. Confirm the reverse proxy sends the fixed `/hook` path to the intended instance.
2. Verify the Talk signing secret (or persisted AppAPI-generated registration secret) and the actual Nextcloud base URL.
3. Check exact stable actor and room grants. Secure mode's empty lists deny. Display names do not authorize.
4. Check `/jobs` or administrative diagnostics privately; an accepted webhook can still be queued or require review.
5. Inspect the selected `HERMES_BIN`, CLI options, profile, model, and tool admission in isolation.

The bridge requires `--query-file`, `--oneshot`, `--quiet`, `--source tool`, and its selected profile/tool options. Unsupported options fail; there is no prompt-in-argv fallback or automatic gateway/provider repair. In Docker, the default image is bridge-only and `HERMES_BIN` must resolve inside the container.

## Authorization, limits, or lifecycle errors

- `401`: signing/bearer/lifecycle credentials are missing or invalid. Delivery, administrative diagnostics, Talk signing, and AppAPI credentials serve different purposes.
- Admission denied: inspect explicit deny lists, exact actor/room IDs, intersected JSON grants, profile conflicts, and shared-native-profile restrictions.
- `413` or invalid request: inspect body limits and request framing without logging raw sensitive payloads.
- `429`: respect peer rate limits and connection bounds; review reverse-proxy topology rather than weakening authentication.
- Pending/ambiguous delivery: verify the intended room receipt and ledger before retrying the same stable delivery ID.
- AppAPI enable HTTP success: inspect `talk_bot_registered` and the actual bot registration. Keep `TALK_BOT_ROUTE=/hook`; alternate registration routes do not change receiver dispatch.

## Tasks appear stuck or cancellation is uncertain

Background notices begin after the soft timeout; heartbeats are not proof of useful model progress. Provider, tool, turn, inactivity, and delegation limits can end work before the bridge hard ceiling.

Use `/job JOB_ID` and `/cancel JOB_ID` as appropriate. `/stop` only denies a pending approval. A stopped local CLI, interrupted host, or exit code does not prove remote/native work settled. Needs-review jobs intentionally retain the room fence. Reconcile actual actions/receipts privately before using reviewed maintenance tooling to release that fence; no general public reconciliation command is provided.

A restarted bridge can resume queued work but does not automatically rerun ambiguous previously running actions. Avoid duplicating tasks as a workaround.

## Approval not accepted

Use the exact command from the current card, including request ID. Only the initiating actor or configured administrator in the same room can decide; expired or consumed requests deny. Reactions require the actual prompt message ID from a successful Talk response. Removed reactions and arbitrary emoji do nothing. Secure mode restricts persistent choices unless explicitly enabled and offered by Hermes. Plain “yes” is not the reliable public-runtime protocol.

## Old context or unexpected memory

`/reset` and `/new` clear only the current scoped short-term Talk files and can record a new command exchange. They do not erase durable memory, legacy history, queue data, or native resumed-session history. Fresh-topic heuristics are English-oriented and can retain ambiguous fragments. Review namespace/user keys, `TALK_MEMORY_RETRIEVAL_SCOPE`, and any configured resume session. See [context isolation](context-isolation.md) and [privacy](privacy.md).

`/memory` and `/status` describe configuration, not full SQLite/provider health. Logging off does not prevent independent conversation persistence.

## Attachments or file search unavailable

Metadata is not content access. Verify the exact safe source path/mount, permitted account, installed decoder, size limit, and supported storage mapping. PDFs need `pdftotext`; scans need separate OCR. Audio needs ffmpeg, whisper.cpp, and a readable configured model. Images also need a configured Hermes vision tool/provider.

URL downloads are opt-in, exact-origin constrained, and reject redirects; interactive share pages may not be direct downloads. SSH search needs pretrusted host keys and scoped roots; it returns metadata rather than file contents or per-user ACL enforcement. Do not expose a Docker socket or broaden sudo just to make a helper work. See [media backends](media-backends.md).

## Scheduled reports do not arrive

Test direct authenticated `/deliver` separately from scheduling. Confirm the plugin target, explicit profile admission, gateway environment, reachable delivery URL, room membership, and configured secret. File installation and plugin listing are not scheduling proof. Verify an automatic due-time run plus receipt using [automation](automation.md). Follow [upgrade rollback](upgrade.md) for interrupted plugin installation; do not edit core/plugin-enabled flags manually.

## Safe diagnostic collection

Record package/Python/Hermes/Nextcloud/Talk versions, sanitized request status, relevant settings names (not secrets), and job state. Keep private backups before maintenance. Never restart unrelated gateways or modify other profiles while diagnosing this bridge.

Contributors reproducing a defect should use disposable HOME/HERMES_HOME
directories without live credentials for unit and fixture tests; see the
[developer guide](developer-guide.md#security-and-release-verification).
