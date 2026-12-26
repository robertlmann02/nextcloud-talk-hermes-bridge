# Changelog

Changes are grouped by version and category. Historical entries describe the
behavior at that version; later entries may change defaults or replace workflows.

## 1.1.5

- Restore three-minute progress notices for long CLI requests without forwarding tool output or adding an immediate text acknowledgment. Set `TALK_PROGRESS_NOTICES=0` to disable notices.
- Enable processing and completion reactions in the sample configuration. Existing reaction preferences are unchanged.

## 1.1.4

- Talk CLI runs now deliver only the completed answer. Background work continues without status posts or completion banners.
- Ignore tool events and terminal previews, keep approval prompts separate, and reject incomplete or ambiguous results. Requires Hermes CLI support for `--format stream-json`.
- New sample configurations disable receipt reactions; existing explicit reaction settings remain opt-in.

## 1.1.3

### Fixed

- Preserve code in quoted messages and keep formatted reset examples from clearing a conversation.
- Stop before waiting for approval if Talk does not confirm delivery of the approval card.
- Apply the same delivery checks to short and multipart proactive posts. Stop at the first unconfirmed part and record the message in history only after every part succeeds.
- Keep scheduling requests and progress questions from starting Team Mode assignments. Recognize requests to draft social status updates as writing tasks.
- Show rejected assignments as failed, distinguish uncertain submissions from rejections and include assignment IDs so users can check progress.

## 1.1.2

### Fixed

- Require explicit reset commands. Preserve comparisons, literal angle brackets, code blocks and quiet-mode answers that resemble CLI output.
- Keep rooms usable when optional SQLite memory cannot open. Record assistant turns in bridge history and local memory only after successful delivery.
- Stop multipart delivery on rejected or ambiguous receipts, including OCS errors inside HTTP success responses. Do not replay uncertain parts.
- Show the newest 20 authorized jobs in the room, applying requester restrictions before the limit.
- Distinguish immediate Team Mode requests from schedule and status messages. Persist scoped instruction-change receipts across restarts. Show success only after the specialist finishes and the result is sent.

### Security

- Apply one specialist request budget across HTTPX and HTTPX2, including SDK retries. Reject incompatible transport boundaries before starting work.

## 1.1.1

### Fixed

- Keep the beginning of long replies and send responses over 32,000 characters in ordered Talk messages.
- Let later messages proceed when execution has finished but the final reply could not be confirmed. Do not replay the task or automatically resend an uncertain delivery. Unresolved execution still requires review.

## 1.1.0

### Added

- Add experimental, default-off Team Mode with configurable specialist responsibilities, real bounded native agent execution, native Kanban dependencies, draft handoffs, targeted revisions, progress/results/cancellation, specialist-scoped Mann Memory, authenticated project-fact approvals, standing preferences, configuration examples, rollback, and Team Mode design notes. Enable it explicitly with `TALK_TEAM_MODE=1` after configuring an authorized scope and compatible runtime; the standard single-assistant path remains the default. Recurring assignments and external OAuth/MCP connectors remain unconnected and disabled.
- Add an explicitly selected native Hermes gateway adapter, package-relative normal plugin discovery, persistent native text/session/tool integration, native command admission using upstream authorization, and installed-package dependency diagnostics. Keep the existing bridge mode as default; document which native capabilities have been exercised and which still require acceptance.
- Add optional processing-status reactions to the existing bridge runtime, so operators can enable start/completion/failure indicators without replacing working media, memory, approvals or scheduling. Reaction failures never replace the handler result or replay work.
- Add thread/silent metadata forwarding and optional bot-authenticated native processing reactions, signed lifecycle notification handling, conflict detection for changed native event content, and exact-reference no-repost receipt reconciliation.
- Add Python 3.11–3.14 CI, syntax/regression/build checks, fatal lint, security/dependency/secret scans, least-privilege workflow permissions and build-only ARM64/x86-64 container CI. Versioned release tags publish the matching AMD64/ARM64 AppAPI image through a separate release workflow; ordinary source pushes do not publish images.

### Changed

- Establish permanent MannIndustries writing and branding standards, reorganize the README around the user experience, and add automated documentation link, formatting, naming, and privacy checks. Clarify native-versus-standard feature evidence, optional memory integration, and voice/media acceptance boundaries without changing application behavior.
- Standardize the product name as Nextcloud Talk Hermes Bridge, identify MannIndustries as developer and maintainer, and refine documentation, neutral examples, developer guidance, and private vulnerability reporting instructions while preserving legal credits and technical identifiers.
- Expand package discovery metadata, project links, and classifiers for the tested Python versions. Keep secure defaults explicit in the container environment.
- Package the sibling Hermes delivery plugin and bridge migration resources in source/wheels/containers. Make the container model backend explicit rather than install a floating unverified Hermes package.

### Fixed

- Align the exported Python package version with the existing 1.1.0 distribution metadata without introducing a new version.
- Quote whitespace-containing example environment values so the documented shell-loading command succeeds.
- Respect concurrency limits below the configured worker count when starting the worker pool, and size delivery reservations independently of inbound payload limits so bounded generated replies can be delivered.

### Security

- Generate a cryptographically random delivery reference when it is missing, explicitly empty, or whitespace-only. Preserve supplied nonempty references and retain the generated reference across the existing rejected-`replyTo` fallback. Add regressions proving null response data does not cause a repost or fabricate a message receipt; production-specific authenticated receipt recovery remains an adapter concern.
- Replace destructive cron-plugin replacement with validated private staging, content hashes, private prior-tree backups, failure rollback, explicit restore, symlink/special-file rejection and serialized idempotent upgrades. CLI defaults to audit; `--apply` is required. Preserve operator-owned extras and never modify configuration or enable plugins automatically.
- Set example YOLO/hook acceptance off, document explicit-preference preservation, backup/rollback and external-memory migration boundaries, native plugin admission, architecture and deployment acceptance gates.
- Align fresh-install tool grants to `web,vision`, YOLO/hooks off, conversation diagnostics off; document operator-owned per-user policy intersections, optional private profile selection, deny precedence and independent persistence. Native SDK callback modules remain separate from the public CLI path.

## 1.0.13

### Added

- Add bounded inbound reply/thread context, explicitly marked as untrusted quoted data, while preserving outgoing thread support and stable Talk user identity.
- Recognize structured reaction and participant events without routing them into unrelated commands, memory writes, or model work. Optional deterministic notices remain off by default.
- Add bounded uploaded-PDF extraction through safe local/container file resolution, with derived user-ID scoping, text/page/file limits, and honest scanned/unavailable-file fallbacks. Include Poppler and SSH client utilities in the Docker runtime.
- Add opt-in SSH metadata-only file search with explicit roots, strict host-key checks, key or environment-only password authentication, quoted queries, and bounded results. No deployment-specific accounts, remote PDF-copy wiring, or secrets are bundled.
- Add regression coverage for fast/background completion, long-request ceilings, failure reporting, transport signatures, PDF event integration, context isolation, and backend security.

### Changed

- Document finite profile-scoped specialist-team delegation allowances; no automatic expansion of unrelated profiles or creation of permanent Talk bots. Remove implicit deployment-specific skill preloads and private memory-env aliases.
- This App Store update also includes the AppAPI Talk-bot auto-provisioning, stable actor identity, and `/new` context-reset support previously published on GitHub in 1.0.12.

### Fixed

- Suppress stale bridge context for greetings and fresh tasks, preserve explicit follow-ups and room-scoped durable-memory boundaries, and use more selective stopword-filtered local-memory searches. Resumed Hermes history remains an independent source of context.

### Security

- Add reaction approvals bound to the actual approval-prompt ID, room, initiating actor or explicit administrator allowlist, expiry, and first-decision-wins rules. Removed reactions never approve; unsupported encodings and missing prompt IDs fail closed. Existing same-room text approval behavior is documented rather than silently broadened.
- Add deterministic `/features`, `/voice`, `/files`, `/send`, `/report`, and approval help. `/stop` only denies a pending approval; it is not advertised as process cancellation.
- Add opt-in image/audio/PDF URL downloads with exact origin allowlists, DNS validation/pinning, TLS validation, no redirects/proxies, private-address opt-in, bounded bytes/time, and private random cache files. Harden file copying and audio conversion against traversal, symlinks, special files, and network playlists.
- Align default runtime and example settings to a 24-hour request ceiling, a 3-minute initial notice, and 3-minute progress reminders. Explicit operator overrides, individual-tool limits, turn budgets, and fail-closed approval timeouts remain in force.
- Reject stale/incomplete App Store payload signature hashes before packaging; unsigned pre-review packages deliberately omit stale signatures. Re-sign final metadata and documentation for release.

## 1.0.12

### Changed

- Document the visible Nextcloud Talk working indicator as the recommended default instead of leaving received reactions disabled.

### Security

- Set production-safe Talk defaults: 3-minute soft timeout, 60-minute hard timeout, 3-minute background heartbeat, 5-minute fail-closed approval timeout, and a `👀` received/working reaction.
- Enable Talk approval prompts in the example environment so protected Hermes actions can be approved or denied from the originating Talk room by default.

## 1.0.11

### Added

- Add regression coverage for HTML/entity-wrapped slash messages and non-slash fallback command forms.

### Security

- Harden Talk bridge command handling so `/help`, `/status`, `/memory`, `/tools`, `/reset`, `/version`, and `/queue` still work when Talk clients wrap slash text in markup or when a client/server intercepts leading slash syntax; users can now use `!status`, `bridge status`, or the bare command word as fallbacks.

## 1.0.10

### Added

- Add `TALK_PERSONA_SYSTEM_PROMPT=0` legacy fallback for older Hermes builds that need persona rules embedded in the user prompt.
- Add slim Talk context packets for resumed Hermes sessions so bridge-managed recent room history is not duplicated when Hermes already replays session history.
- Add regression coverage for ephemeral persona wiring, legacy fallback behavior, and history omission in resumed/slim context packets.

### Fixed

- Fix issue #6 context amplifier by moving stable bridge persona/rules out of persisted `hermes chat -q` user payloads and into `HERMES_EPHEMERAL_SYSTEM_PROMPT` by default.

## 1.0.9

### Security

- Add optional Nextcloud Talk approval prompts for protected Hermes actions.
- Relay redacted approval requests into the originating Talk room and accept `/approve once`, `/approve session`, `/approve always`, or `/deny` replies.
- Keep approval decisions room-scoped, deny on timeout, and preserve existing long-running background behavior.

## 1.0.8

### Added

- Add `TALK_MEMORY_RETRIEVAL_SCOPE=workspace` as an explicit opt-in escape hatch for deliberate cross-room diagnostics.
- Add regression coverage for two-room isolation while keeping durable namespace memories available.

### Changed

- Default local-memory raw Talk message retrieval to the current room/session so vague follow-ups do not pull chat history from another conversation in the same namespace.

## 1.0.7

### Added

- Add Nextcloud Talk thread support for bot posts and proactive `/deliver` calls.
- Allow `/deliver` payloads to create a Talk thread with `threadTitle` / `thread_title` or reply into an existing thread with `threadId` / `thread_id`.
- Pass through optional `silent` and `referenceId` / `reference_id` bot-message fields for scheduled/threaded delivery.

### Fixed

- Map Hermes adapter thread IDs to Talk `threadId` instead of incorrectly treating them as `replyTo` message IDs.

## 1.0.6

### Added

- Add optional Nextcloud Talk received-reaction acknowledgements via `TALK_RECEIVED_REACTION`.

### Changed

- Use Talk's signed bot reaction endpoint as a best-effort pre-Hermes acknowledgement without replacing existing `Working.` / background heartbeat messages.
- Keep reaction failures non-blocking so the final Hermes reply still posts normally.

## 1.0.5

### Changed

- Make the Nextcloud Talk cron adapter satisfy Hermes' platform adapter startup contract while remaining delivery-only for inbound Talk traffic.
- Return a real boolean from plugin config validation so missing delivery environment variables are rejected correctly.

### Fixed

- Fix Hermes gateway startup crash when the native `nextcloud_talk` platform plugin is enabled for cron delivery.

## 1.0.4

### Added

- Ship native Hermes `deliver=nextcloud_talk` cron delivery support through the bridge-owned platform plugin and installer.
- Add README setup instructions for installing the native plugin into a Hermes Agent tree.

### Fixed

- Keep `/deliver` successful after a Talk post even if optional local memory sync fails, so a bad memory database cannot make Hermes mark an already-posted cron message as failed.

## 1.0.3

### Fixed

- Add a Talk context-priority guard so vague follow-ups prioritize the newest user request and relevant source, session, and Git history over unrelated prior room state.

## 1.0.2

### Added

- Add regression coverage for Docker-unavailable voice-message handling and missing optional media helper commands.

### Changed

- Keep public example skill preloads generic and correct App Store submission notes to the current release tag.

### Security

- Harden optional Talk voice transcription and media/image resolution so missing local helper commands such as `docker`, `sudo`, `ffmpeg`, or whisper.cpp return best-effort fallbacks instead of crashing webhook extraction.

## 1.0.1

### Added

- Add built-in Talk slash-command emulation for `/help`, `/status`, `/memory`, `/tools`, `/reset`, `/version`, and `/queue` so Nextcloud Talk users can use Telegram-style text commands through the bridge even though native Talk chat commands were removed in favor of bots.
- Add regression coverage proving slash commands post directly from the bridge without spawning Hermes for simple status/reset commands.

## 1.0.0

### Added

- Add Talk-visible Hermes skill-management guidance: when the `skills` toolset is enabled, Hermes is prompted to report created/updated/deleted skill names in the final Nextcloud Talk reply.
- Add Talk image-share vision handling: the bridge resolves uploaded/shared images to a local readable cache and injects a `vision_analyze` instruction so Hermes can inspect pictures directly from Nextcloud Talk without asking users for an extra upload step.

### Changed

- Promote the bridge to version 1.0.0 following production deployment.

## 0.2.0

### Added

- Add Nextcloud AppAPI/External App metadata for App Store submission.
- Add Docker packaging for the bridge runtime with Hermes Agent installed in the container.
- Add AppAPI lifecycle endpoints: `/heartbeat`, `/init`, and `/enabled`.
- Add release scripts for CSR generation, app signing, and App Store tarball creation.
- Add CI and GHCR Docker publish workflows.

### Changed

- Keep public App Store submission docs concise by omitting certificate-request/key-handling instructions.
- Preserve the Talk context packet header/persona instructions when large local memory context must be truncated.

## 0.1.4 - 2026-06-17

### Added

- Add an optional `NEXTCLOUD_AI_CONTEXT` hook that injects bounded Nextcloud document/file search context into Hermes prompts when explicitly enabled.

## 0.1.3 - 2026-06-08

### Added

- Add optional local voice-message transcription for Nextcloud Talk audio/file-share webhook payloads using ffmpeg plus whisper.cpp when local Nextcloud data access is available.

### Fixed

- Correct the previous voice-message behavior where audio shares were only described as uploaded files and the assistant had to ask for typed text even when the audio file was locally available.
- Keep transcription best-effort: if local file resolution or transcription is unavailable, the bridge still handles the Talk file event without crashing.

## 0.1.2 - 2026-06-07

### Added

- Accept rendered Nextcloud Talk file-placeholder events where webhook content uses `{"message":"{file}","parameters":{"file":...}}` instead of `file_shared`, including non-Create `Activity` events for voice recordings.

### Changed

- Use file-object MIME type/path/name metadata when explicit `metaData` is absent, so audio shares are still identifiable by `audio/*` MIME values or file names.

## 0.1.1 - 2026-06-07

### Added

- Accept Nextcloud Talk `file_shared` JSON events even when the object type is not `Note` or the activity type is a non-Create file-share event, covering uploaded files and voice-message shares that some Talk deployments emit outside normal text-message events.
- Add regression tests for normal text, bot-loop suppression, non-Note voice/file-share extraction, missing actor names, and unrelated non-Note rejection.

### Changed

- Preserve a guard against unrelated non-Note Create events so the bridge does not treat arbitrary object payloads as chat messages.

### Fixed

- Keep actor-name extraction safely quoted/defaulted for voice/file-share handling to avoid crashes when actor names are absent.
- Fix editable-install package discovery so `systemd/` is excluded from the Python package set.
