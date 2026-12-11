# Nextcloud Talk Hermes Bridge

**MannIndustries · 1.1.0 candidate (unreleased).** Integration is work in progress: packaging or standalone tests do not establish a green full suite, production readiness, deployment or App Store release. See [upgrade/rollback](docs/upgrade.md), [architecture/status](docs/architecture.md), [security](SECURITY.md) and [installation](docs/installation.md).


A small webhook bridge that connects a Nextcloud Talk bot to [Hermes Agent](https://hermes-agent.nousresearch.com/docs).

It receives signed Nextcloud Talk bot webhook events, runs `hermes chat -q` with a configurable profile/persona/toolset, and posts the final answer back to the Talk room with signed bot messages.

## Features

- Verifies Nextcloud Talk webhook signatures.
- Posts signed bot replies back to the same Talk room.
- Supports authenticated proactive delivery for scheduled reports, monitoring alerts, and Hermes cron/webhook jobs via `POST /deliver`.
- Ignores bot-originated messages to avoid reply loops.
- Preserves short-term per-room context for follow-ups like “make it shorter” or “continue that.”
- Adds a stale-context guard that treats the newest user message as controlling and tells Hermes to use session/source/git history for “what we had before” style requests instead of blindly trusting old room state.
- Optionally enriches prompts from a local SQLite memory service: workspace, peers, sessions, messages, conclusions, and representation cards.
- Passes uploaded-file metadata from Talk events into the Hermes prompt.
- Handles Talk file-share and voice-message webhook shapes that arrive as non-Note JSON Create events.
- Optionally transcribes Talk voice/audio shares when the bridge host has local Nextcloud file access, ffmpeg, and whisper.cpp available.
- Resolves Talk image shares into a local readable cache and instructs Hermes to call `vision_analyze`, so assistants can inspect uploaded pictures without asking the user to re-upload them elsewhere.
- Reads uploaded PDFs through configured safe file access, with bounded text extraction and an honest fallback for scanned/unavailable documents.
- Supports opt-in trusted-origin image/audio/PDF downloads and administrator-scoped SSH filename search; both remain disabled until explicitly configured.
- Preserves bounded inbound reply/thread context, handles typed reaction/participant events without accidental model work, and supports fail-closed reaction approvals bound to the actual prompt and requesting actor.
- Suppresses stale bridge context on greetings and fresh tasks while retaining explicit follow-ups and room-isolated memory retrieval.
- Supports Hermes profiles, skills, toolsets, and source labels.
- Supports long-running jobs with background wait + heartbeat messages.
- Uses only Python standard library at runtime.

## Requirements

- Python 3.11+
- A working Hermes Agent CLI (`hermes`)
- A Nextcloud server with the Talk app and Talk bot webhook support
- For AppAPI ExApp auto-provisioning: Nextcloud Talk/Spreed **24.0.5 or newer**
- A public or reverse-proxied HTTPS endpoint pointing to this bridge's `/hook` path

## Install

```bash
git clone https://github.com/robertlmann02/nextcloud-talk-hermes-bridge.git
cd nextcloud-talk-hermes-bridge
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
test -e .env || (umask 077; cp .env.example .env)
```

Edit `.env`:

```bash
# AppAPI ExApp installs on Nextcloud Talk 24.0.5 or newer auto-provision
# the Talk bot during /enabled. TALK_BOT_SECRET is only needed for legacy
# manual Talk bot registrations.
# TALK_BOT_SECRET=replace-with-nextcloud-talk-bot-secret
TALK_BOT_ROUTE=/hook
TALK_BOT_NAME=Hermes Talk Assistant
TALK_BOT_DESCRIPTION=Hermes Agent bridge for Nextcloud Talk
TALK_DELIVER_SECRET=replace-with-bridge-delivery-api-key
NEXTCLOUD_URL=https://nextcloud.example.com
TALK_BRIDGE_PORT=8788
HERMES_BIN=/path/to/hermes
HERMES_PROFILE=default
HERMES_TOOLSETS=web,vision
HERMES_YOLO=0
HERMES_ACCEPT_HOOKS=0
TALK_LOG_CONVERSATIONS=0
# Exact stable IDs, not display names; empty grants deny in secure mode.
TALK_AUTHORIZED_USERS=alice
TALK_ALLOWED_ROOMS=example-room
HERMES_HOME_DIR=/home/your-user
ASSISTANT_NAME=Hermes Talk Assistant
ASSISTANT_ROLE=You are a helpful private assistant inside Nextcloud Talk.
```

Run locally:

```bash
set -a
. ./.env
set +a
python -m nextcloud_talk_hermes_bridge.bridge
```

Health check:

```bash
curl http://127.0.0.1:8788/health
# ok
```

## systemd user service

```bash
mkdir -p ~/.config/systemd/user
cp systemd/nextcloud-talk-hermes-bridge.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now nextcloud-talk-hermes-bridge.service
systemctl --user status nextcloud-talk-hermes-bridge.service
```

The sample unit assumes the repo lives at:

```text
~/nextcloud-talk-hermes-bridge
```

Adjust `WorkingDirectory`, `EnvironmentFile`, and `ExecStart` if you install elsewhere.

## Nextcloud Talk bot setup

### AppAPI ExApp auto-provisioning

On Nextcloud Talk/Spreed **24.0.5 or newer**, AppAPI ExApp installs can provision the Talk bot automatically. When AppAPI calls this bridge's `/enabled` lifecycle hook with `enabled=1`, the bridge calls AppAPI's own `registerExAppTalkBot()` OCS route with:

- Bot name: `TALK_BOT_NAME`, default `ASSISTANT_NAME`
- Bot route: `TALK_BOT_ROUTE`, default `/hook`
- Description: `TALK_BOT_DESCRIPTION`

AppAPI registers the Talk bot, creates the AppAPI proxy URL for the ExApp route, mints the Talk bot secret, and returns the bot id and secret. The bridge stores that generated secret in persistent state and uses it for signed Talk webhook validation and outgoing bot messages. This removes the normal manual admin-panel step of creating a Talk bot and copying a secret into `TALK_BOT_SECRET`.

When AppAPI calls `/enabled` with `enabled=0`, the bridge calls `unregisterExAppTalkBot()` for the configured route and clears the stored registration state.

`TALK_BOT_SECRET` is still supported as a legacy fallback for manual/non-AppAPI deployments, but it is not required for the AppAPI auto-provisioned path.

### Legacy/manual registration

Exact admin screens vary by Nextcloud/Talk version, but the bridge expects:

- Webhook URL: `https://your-public-host.example.com/hook`
- Shared secret: same value as `TALK_BOT_SECRET`
- Bot URL base / Nextcloud URL: same base as `NEXTCLOUD_URL`, for example `https://nextcloud.example.com`

The bridge handles:

- Incoming webhook signature headers:
  - `X-Nextcloud-Talk-Random`
  - `X-Nextcloud-Talk-Signature`
- Outgoing bot message signature headers:
  - `X-Nextcloud-Talk-Bot-Random`
  - `X-Nextcloud-Talk-Bot-Signature`

## Important configuration

- `HERMES_PROFILE`: Hermes profile to run, such as `default` or a dedicated assistant profile.
- `TALK_BOT_ROUTE`: ExApp Talk bot route registered through AppAPI. Defaults to `/hook`.
- `TALK_BOT_NAME`: display name used when auto-registering the Talk bot through AppAPI. Defaults to `ASSISTANT_NAME`.
- `TALK_BOT_DESCRIPTION`: description used when auto-registering the Talk bot through AppAPI.
- `TALK_BOT_SECRET`: legacy/manual Talk bot shared secret fallback. AppAPI ExApp installs on Talk/Spreed 24.0.5 or newer generate and persist this automatically instead.
- `TALK_DELIVER_SECRET`: separate bearer token for proactive outbound delivery calls to `/deliver`. Keep this distinct from any Talk bot secret.
- `HERMES_TOOLSETS`: comma-separated operator ceiling, default `web,vision`; room and per-user JSON policy can narrow it. See [policy configuration](docs/operator-policy.md).
- `TALK_POLICY_USERS`: operator-defined JSON keyed by stable actor ID, supporting tool restrictions, optional private profile and explicit deny; conflicting room/user profiles fail closed, and deny overrides admin.
- `TALK_LOG_CONVERSATIONS`: optional sensitive diagnostic content, off by default. This does not disable queue/state, room context, memory or native Hermes session persistence.
- `HERMES_SKILLS`: comma-separated skills to pre-load.
- `TALK_BRIDGE_SKILL_STATUS`: `1`/`0` toggle. When enabled, the bridge prompt tells Hermes to explicitly report any skill creation, patch, edit, or deletion in its final Talk reply, including the skill names changed.
- `TALK_RECEIVED_REACTION`: optional emoji reaction, recommended `👀`, that the bridge adds to an inbound Talk message before Hermes starts working. Reaction failures are logged but never block the final reply or background heartbeat messages.
- `HERMES_YOLO`: `1` enables non-interactive tool execution. New installations should leave this `0` and `HERMES_ACCEPT_HOOKS=0`; preserve explicit existing upgrade preferences.
- `TALK_BRIDGE_SOFT_TIMEOUT`: seconds before the bridge posts a “still working” notice and keeps waiting. Recommended production default: `180`.
- `TALK_BRIDGE_HARD_TIMEOUT`: maximum runtime before stopping the Hermes process. Default: `86400` (24 hours). Set a smaller ceiling, such as `3600`, for lower-cost unattended workloads. This is a request ceiling, not a promise to bypass provider, individual-tool, inactivity, or agent-turn limits.
- `TALK_BRIDGE_BACKGROUND_HEARTBEAT`: seconds between long-running background heartbeat messages. Recommended production default: `180`.
- `TALK_CONTEXT_DIR`: where room context JSONL files are stored. The generated context packet includes a priority rule: newest user message first, room state lower priority, and source/session/git history for “what was there before” requests.
- `TALK_CONTEXT_INCLUDE_HISTORY`: optional `1`/`0` override for inlining bridge-managed recent Talk turns into each Hermes `-q` payload. Defaults to `1` for one-shot sessions and `0` when `TALK_HERMES_RESUME_SESSION`, `HERMES_RESUME_SESSION`, or `HERMES_SESSION_ID` is set, because Hermes resume already replays session history.
- `TALK_PERSONA_SYSTEM_PROMPT`: `1` by default, which sends stable bridge persona/rules through Hermes' non-persisted `HERMES_EPHEMERAL_SYSTEM_PROMPT` instead of embedding them in every persisted user prompt. Set to `0` only for older Hermes builds that do not support the ephemeral prompt environment variable.
- `TALK_LOCAL_MEMORY_CONTEXT`: `1`/`0` toggle for local SQLite memory context injection. Defaults to `1`.
- `TALK_MEMORY_NAMESPACE`: memory workspace/namespace for this bridge, for example `personal`, `assistant`, or `support`. Defaults to `HERMES_PROFILE`, otherwise `default`.
- `TALK_MEMORY_DB_PATH`: optional path to a compatible SQLite memory database. Defaults to `$HERMES_HOME/local-memory/memory.sqlite3`.
- `TALK_MEMORY_RETRIEVAL_SCOPE`: `room` by default. Room mode keeps raw indexed Talk messages limited to the current room/session while still allowing durable namespace memories and representation cards. Set to `workspace` only for deliberate cross-room diagnostics.
- `TALK_APPROVAL_PROMPTS`: optional approval broker. Set to `1` to relay Hermes protected-action prompts into the same Talk room. Approval replies supported: `/approve once`, `/approve session`, `/approve always`, `/deny`, plus simple yes/no aliases. When enabled, the bridge omits `--yolo` so Hermes can request approvals.
- `TALK_APPROVAL_TIMEOUT`: approval wait timeout in seconds, default `300`; timeout denies fail-closed.
- `TALK_APPROVAL_ADMIN_ACTORS`: optional exact raw actor-ID allowlist for reaction approval controls; the originating actor is otherwise required. The 1.0.13 text path was only room-bound; do not expose that legacy behavior to untrusted participants. Candidate actor binding requires regression verification before deployment.
- `TALK_EVENT_NOTIFICATIONS`: `0` by default; optional deterministic notices for supported typed reaction/participant events, never an instruction to start Hermes.

Detailed configuration, security boundaries, and limitations:

- [Reply context, typed events, reaction approvals, and command help](docs/talk-events.md)
- [PDF reading, trusted downloads, and SSH metadata search](docs/media-backends.md)
- [Fresh-topic context and local-memory retrieval](docs/context-isolation.md)

Optional Nextcloud AI/document context settings:

- `NEXTCLOUD_AI_CONTEXT`: `1`/`0` toggle for injecting bounded candidate file matches into the Hermes prompt. Defaults to `0`.
- `NEXTCLOUD_AI_CONTEXT_MODE`: `files_search` / `ocs_files` for Nextcloud OCS file search.
- `NEXTCLOUD_AI_USER` / `NEXTCLOUD_AI_APP_PASSWORD`: Nextcloud user/app password for OCS file search.
- `NEXTCLOUD_AI_CONTEXT_LIMIT`, `NEXTCLOUD_AI_CONTEXT_MAX_CHARS`, `NEXTCLOUD_AI_CONTEXT_TIMEOUT`, and `NEXTCLOUD_AI_CONTEXT_MIN_QUERY_CHARS`: bounds for result count, injected context size, network/process timeout, and query filtering.

Optional voice/audio transcription settings:

- `NEXTCLOUD_DATA_ROOT`: local Nextcloud data root, used to resolve shared audio files. Defaults to `/var/www/html/data`.
- `TALK_NEXTCLOUD_CONTAINER`: Docker container name used for resolving share IDs through Nextcloud config/PDO. Defaults to `nextcloud`.
- `TALK_NEXTCLOUD_USER`: fallback Nextcloud user ID for rendered `{file}` payloads that only include a display path/name.
- `TALK_FFMPEG_BIN`: ffmpeg binary for converting audio before transcription. Defaults to `ffmpeg`.
- `TALK_WHISPER_BIN`: whisper.cpp binary. Defaults to `whisper-cli`.
- `TALK_WHISPER_MODEL`: whisper.cpp model path. If unset or missing, transcription is skipped.
- `TALK_TRANSCRIBE_MAX_BYTES`: max audio file size to transcribe. Defaults to 50 MiB.
- `TALK_TRANSCRIBE_TIMEOUT`: transcription timeout in seconds. Defaults to 180.

Optional image/media vision settings:

- `TALK_MEDIA_CACHE_DIR`: cache directory for user-readable copies of Talk image shares. Defaults to `~/.cache/talk-media-vision`.
- `TALK_IMAGE_MAX_BYTES`: max image file size to copy for vision analysis. Defaults to 25 MiB.

## Proactive delivery and native Hermes cron delivery

`POST /deliver` lets a trusted local scheduler, Hermes cron job, or monitoring webhook post a bot message into a Talk room without waiting for an inbound Talk webhook first.

For Hermes cron, this repository ships a native `nextcloud_talk` delivery integration. Install the bridge package, then install the bundled Hermes platform into the Hermes Agent tree:

```bash
nextcloud-talk-hermes-cron-install --hermes-repo /path/to/hermes-agent --dry-run
# After reviewing and stopping the selected gateway with operator approval:
nextcloud-talk-hermes-cron-install --hermes-repo /path/to/hermes-agent --apply
```

Set the Hermes gateway environment:

```bash
NEXTCLOUD_TALK_DELIVER_URL=http://127.0.0.1:8788/deliver
NEXTCLOUD_TALK_HOME_ROOM=abc123
NEXTCLOUD_TALK_DELIVER_SECRET=replace-with-bridge-delivery-api-key
```

File installation never enables plugins or edits Hermes core/config. On newer Hermes,
inspect `hermes --profile <name> plugins list`; explicitly enable the exact reported
ID with `hermes --profile <name> plugins enable nextcloud_talk-platform` only if
listed and authorized. Do not bypass admission by editing enabled flags. Follow
[upgrade guidance](docs/upgrade.md) for fixed-environment launcher restrictions.
Restart the selected gateway only with approval, then verify automatic due-time
delivery and the actual room receipt. Plugin listing or manual delivery is not
end-to-end scheduling proof.

After those compatibility gates, cron jobs can use native delivery:

```bash
hermes cron create "0 8 * * *" "Write a short morning status report." --deliver nextcloud_talk
```

This is not a per-job script. Hermes registers `nextcloud_talk` as a platform delivery target and uses the bridge's standalone `/deliver` sender for scheduled output.

```bash
curl -X POST http://127.0.0.1:8788/deliver \
  -H "Authorization: Bearer <delivery-secret>" \
  -H "Content-Type: application/json" \
  -d '{"room_token":"abc123","message":"Daily status report: all services healthy."}'
```

Request fields:

- `room_token` or `token`: required Talk room token.
- `message`: required bot message text.
- `actor`: optional source label for bridge logs, for example `cron` or `monitoring`.
- `reply_to` / `replyTo`: optional Talk message ID to reply to; usually omitted for scheduled posts.
- `thread_title` / `threadTitle`: optional Talk thread title. When set without `reply_to`, Talk creates a thread for the bot message on servers with thread support.
- `thread_id` / `threadId`: optional Talk thread ID. When set without `reply_to`, Talk posts into that existing thread without quoting a specific message.
- `silent`: optional boolean to suppress notifications for the bot message.
- `reference_id` / `referenceId`: optional app-defined reference ID for later correlation.

Responses are JSON. A successful delivery returns:

```json
{"ok": true, "status": "delivered", "room_token": "abc123", "post_status": 200}
```

When delivery succeeds, the bridge records the outbound assistant message in the same short-term room context and local SQLite memory path used for normal reactive replies. That way, if a user responds to a scheduled report with “what did you mean by that?”, Hermes can see the proactive message as prior assistant context.

## Hermes skill creation from Talk

The bridge can let Hermes create or update skills only when an operator explicitly grants the `skills` toolset and the selected Hermes profile permits it. Fresh installs default to `HERMES_TOOLSETS=web,vision`, not skill writing, terminal access or delegation. Global, room and per-user tool grants intersect; a user cannot expand them by asking in a message. See [operator policy and private logging](docs/operator-policy.md).

For visibility in Nextcloud Talk, `TALK_BRIDGE_SKILL_STATUS=1` is enabled by default. With that setting, the bridge instructs Hermes to state skill changes in the final Talk reply, for example:

```text
Skills changed: created field-service-workflow; patched custom-linux-live-build
```

If no skill is created, Hermes should say so when the user specifically asked for a skill. Keep `HERMES_YOLO` and broad toolsets limited to trusted private assistants, because skill tools can write durable procedure files under the selected Hermes profile.

## Long requests and specialist teams

The bridge defaults to a 24-hour request ceiling, a first background notice after
3 minutes, and progress reminders every 3 minutes. Existing deployments that
explicitly set `TALK_BRIDGE_HARD_TIMEOUT` keep that value; update the environment
and restart the bridge to opt into a different ceiling. Provider errors, individual
tool timeouts, inactivity limits, and `HERMES_MAX_TURNS` remain independent limits.
Approvals still deny after `TALK_APPROVAL_TIMEOUT`; a long task must not silently
extend an unanswered permission prompt for 24 hours.

The bridge invokes `hermes chat -q`, so Hermes' **one-shot delegation allowance**
also applies. Current Hermes versions default to two child agents per one-shot
request, independently of concurrency. A ten-task batch can therefore be rejected
with `0/2 subagents used`: that means the batch exceeds the allowance, not that
provider credits are exhausted. For a trusted, explicitly authorized ten-role
team, configure **only its selected Hermes profile**:

```yaml
delegation:
  oneshot_max_children: 10
  max_concurrent_children: 10
  max_spawn_depth: 1
```

Merge these keys into the profile's existing configuration rather than replacing
the entire file. Keep a finite cap: child agents consume provider tokens and
resources independently. The bridge does not raise this cap, edit other profiles,
or disable permission checks automatically. Use only installed skills in
`HERMES_SKILLS`; the runtime no longer assumes deployment-specific skill names.

Delegated specialists perform bounded assignments and report to their coordinator.
A roster or completed assignment does **not** create a permanent assistant or a
separate Talk bot. Independent Talk assistants require their own isolated
profiles, services, credentials, bot registrations, and room membership.

## Local SQLite memory service

The bridge includes an optional local SQLite memory service for deployments that need better follow-up handling than short-term room history alone.

When `TALK_LOCAL_MEMORY_CONTEXT=1`, the bridge will:

- create/use a local SQLite database at `TALK_MEMORY_DB_PATH` or `$HERMES_HOME/local-memory/memory.sqlite3`;
- keep memory separated by `TALK_MEMORY_NAMESPACE`;
- index Talk/Hermes messages with FTS5;
- keep raw indexed Talk message retrieval scoped to the current room/session by default so one room's follow-up context does not leak into another;
- read compatible durable memories, conclusions, and representation cards when building the prompt context;
- avoid mixing namespaces across assistants, users, or bridge instances.

This is local-only storage. It does not require a cloud memory provider.

## Security notes

- Do **not** commit `.env` or log files.
- Use a strong random `TALK_BOT_SECRET`.
- Run this bridge as a limited user.
- Be careful with `HERMES_YOLO=1` and broad toolsets. That is powerful and should only be used where the Hermes profile and host are trusted.
- Put the bridge behind HTTPS.
- Keep separate assistants/users in separate Hermes profiles and separate bridge instances.

## Development checks

```bash
python -m compileall nextcloud_talk_hermes_bridge
python -m unittest discover -s tests -q
```

Use disposable HOME/HERMES_HOME directories without live credentials.

## Nextcloud App Store / AppAPI ExApp package

This repository now includes an Option A Nextcloud External App (ExApp) wrapper for App Store submission. The App Store app ID is `hermes_talk_bridge`, and the runtime is delivered as an AppAPI-managed Docker image declared in `appinfo/info.xml`.

AppAPI lifecycle endpoints implemented by the bridge:

- `GET /heartbeat` — AppAPI health probe.
- `POST /init` — initialization acknowledgement.
- `PUT /enabled?enabled=1|0` — enable/disable lifecycle acknowledgement.
- `POST /hook` — Nextcloud Talk bot webhook receiver.
- `POST /deliver` — authenticated proactive delivery endpoint for cron/report/alert messages.

Build and smoke-test locally before release:

```bash
python -m compileall nextcloud_talk_hermes_bridge
python -m pytest -q
python scripts/build_appstore_package.py --allow-unsigned
docker build -t nextcloud-talk-hermes-bridge:local .
```

For App Store packaging details, see `EXAPP_SUBMISSION.md`.


## Talk slash commands

Nextcloud Talk server/client handling of leading-slash text varies by version and client. The bridge first handles normal slash forms like `/status` or `Assistant /status`. If a client intercepts those before they reach the bot, use one of the bridge-safe fallbacks instead: `!status`, `bridge status`, `Assistant status`, or just `status` in the bot room.

| Command | Purpose |
|---|---|
| `/help` | Show available bridge commands. |
| `/status` | Show bridge, Hermes profile, memory namespace, and toolset status. |
| `/memory` | Show whether local memory / Talk context is enabled and configured. |
| `/tools` | Show enabled Hermes toolsets. |
| `/reset` | Clear the current room's short-term Talk context while retaining durable memory. |
| `/version` | Show bridge app/version information. |
| `/queue` | Explain long-running/background task behavior and timeout settings. |

Slash commands are handled by the bridge before invoking Hermes when possible, so lightweight status/reset commands stay fast and do not spend model tokens.
