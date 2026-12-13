# Nextcloud Talk Hermes Bridge

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11–3.14](https://img.shields.io/badge/Python-3.11%E2%80%933.14-blue.svg)](.github/workflows/ci.yml)
[![CI](https://github.com/robertlmann02/nextcloud-talk-hermes-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/robertlmann02/nextcloud-talk-hermes-bridge/actions/workflows/ci.yml)

**A self-hosted AI integration for Nextcloud Talk. Developed and maintained by MannIndustries.**

Connect a Talk bot to an operator-configured Hermes Agent installation. Ask questions, work with supported attachments, continue conversations, and receive scheduled reports in Talk while controlling permitted users, rooms, profiles, and tools.

This is an independent integration, not an official Nextcloud or Hermes product. Self-hosting controls bridge deployment and storage; it does **not** make external model or tool processing local. Read [privacy and data handling](docs/privacy.md) before inviting users.

## Features

- Signed webhook intake and signed Talk replies, with bot-loop suppression.
- Optional processing-status reactions on the existing bridge path (`TALK_PROCESSING_REACTIONS=1`), without switching execution modes.
- Explicit user/room admission and intersecting global, room, and user tool grants.
- Durable queued work, bounded workers, per-room ordering, duplicate-event protection, and job inspection/cancellation requests.
- Short-term conversation context and optional compatible SQLite memory, with room-scoped raw-message retrieval and user-level context keys.
- Actor-bound protected-action approvals through text or supported reactions.
- Conditional image access for Hermes vision, local audio transcription, and bounded PDF text extraction.
- Authenticated proactive delivery for reports and alerts, plus a bundled native Hermes cron delivery plugin.
- Long-task background notices and heartbeats, and AppAPI lifecycle endpoints.
- Python standard-library bridge runtime without mandatory Python runtime dependencies. Hermes and optional media executables are separate requirements.

## How it works

```mermaid
flowchart LR
    Talk[Nextcloud Talk] -->|Signed webhook| Bridge[Bridge authentication and policy]
    Bridge --> Queue[Durable queue and workers]
    Queue <--> Context[Scoped history and optional SQLite memory]
    Queue --> CLI[Configured Hermes CLI and profile]
    CLI --> Providers[Configured models and tools]
    CLI --> Reply[Signed Talk reply]
    Reply --> Talk
    Cron[Trusted scheduler or Hermes cron plugin] -->|Bearer-authenticated delivery| Delivery[Bridge delivery endpoint]
    Delivery --> Talk
```

The default bridge uses the Hermes CLI subprocess transport. An experimental, explicitly selected native gateway adapter is also available in this development tree; it does not replace legacy mode or certify complete Telegram parity. See [native feature status](docs/native-feature-status.md), [native installation gates](docs/native-installation.md), and the [source parity baseline](docs/telegram-parity-baseline.md). SDK/callback and artifact-publication primitives are not automatically enabled public capabilities. See [architecture](docs/architecture.md).

## System requirements

- Python 3.11 or newer; GitHub Actions tests Python 3.11–3.14.
- Linux/POSIX for process control and filesystem locking.
- Nextcloud with Talk bot webhook support and administrator access to register a bot.
- A separately installed and configured Hermes CLI supporting `chat --query-file`, `--oneshot`, `--quiet`, `--source tool`, profiles, and selected toolsets.
- An HTTPS reverse proxy allowing Nextcloud to reach `/hook`, and outbound connectivity to Nextcloud and configured providers.
- Optional media dependencies and permitted file access: see [media backends](docs/media-backends.md).

Docker packages the bridge, not a ready-to-use Hermes model runtime. AppAPI provisioning requires compatible Nextcloud/Talk/AppAPI versions; see [installation](docs/installation.md).

## Quick start

Use a dedicated service account and a configured Hermes profile. For an existing deployment, follow [upgrade guidance](docs/upgrade.md) instead.

```bash
git clone https://github.com/robertlmann02/nextcloud-talk-hermes-bridge.git
cd nextcloud-talk-hermes-bridge
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
test -e .env || (umask 077; cp .env.example .env)
```

Edit `.env` before starting. Replace example paths and secrets, and supply **exact stable actor IDs and room tokens**, not display names. Secure mode denies access when admission lists are empty. For a manual Talk bot, the minimum settings include:

```dotenv
NEXTCLOUD_URL=https://nextcloud.example.com
TALK_BOT_SECRET=replace-with-your-bot-registration-secret
TALK_BRIDGE_BIND=127.0.0.1
TALK_BRIDGE_PORT=8788
TALK_POLICY_MODE=secure
TALK_AUTHORIZED_USERS=example-user
TALK_ALLOWED_ROOMS=example-room-token
HERMES_BIN=/absolute/path/to/hermes
HERMES_PROFILE=default
HERMES_HOME_DIR=/home/example-user
HERMES_TOOLSETS=web,vision
HERMES_YOLO=0
HERMES_ACCEPT_HOOKS=0
TALK_APPROVAL_PROMPTS=1
TALK_LOG_CONVERSATIONS=0
```

Review additional paths in the example file. The supplied template supports shell loading and systemd environment files. Preserve quotes around values containing spaces or JSON, and quote shell metacharacters when editing. The bridge does not load `.env` automatically.

For a foreground run, load the edited environment before starting the bridge:

```bash
set -a
. ./.env
set +a
nextcloud-talk-hermes-bridge
```

From another terminal:

```bash
curl --fail http://127.0.0.1:8788/health
curl --fail http://127.0.0.1:8788/ready
```

Health returns JSON with `status: "ok"`; readiness reports whether the bridge runtime exists. Neither checks model credentials or proves Talk delivery. Register the bot with webhook URL `https://bridge.example.com/hook`, set the same secret in Talk and the bridge, add the bot to the permitted room, and send a message from an authorized user. Confirm the signed reply before opening access more widely.

## Deployment

Choose a [source/systemd or Docker/AppAPI deployment](docs/installation.md). The systemd template assumes `~/nextcloud-talk-hermes-bridge` and its `.venv`; inspect paths before installing it. Keep the host listener on loopback behind HTTPS. Set the bind address explicitly: without the example environment, the runtime can listen on all interfaces.

AppAPI can register a bot through authenticated `/enabled` and persist its generated secret. Manual installations use `TALK_BOT_SECRET`. An AppAPI package, container build, and App Store listing are different things; packaging is not evidence of publication.

## Configuration

Start with [.env.example](.env.example), then use [configuration](docs/configuration.md) for settings and resource limits and [operator policy](docs/operator-policy.md) for authorization.

Keep `HERMES_TOOLSETS=web,vision`, `HERMES_YOLO=0`, and `HERMES_ACCEPT_HOOKS=0` unless explicitly reviewed. `HERMES_SKILLS` preloads installed skills. Granting the `skills` toolset can permit durable skill edits; `TALK_BRIDGE_SKILL_STATUS=1` asks Hermes to report them but is not an audit or permission boundary.

## Usage and commands

Send a task such as “Summarize these requirements” or follow up with “Make it shorter.” Uploads supply metadata; content access depends on configured backends. Answers and approval prompts are visible to participants who can read the room.

| Command | Purpose |
| --- | --- |
| `/help`, `/features` | Command and capability help. |
| `/status`, `/report`, `/version` | Configuration/status summary and version. |
| `/memory`, `/tools` | Configuration summaries, not functional provider tests. |
| `/reset`, `/new` | Reset scoped short-term Talk context, not durable memory or native sessions. |
| `/queue` | Explain long-task timeout settings. |
| `/jobs`, `/job JOB_ID` | Inspect permitted jobs in this room. |
| `/cancel JOB_ID` | Request cancellation; inspect job state before retrying uncertain work. |
| `/voice`, `/files`, `/send` | Media and delivery help; no mode switch or message sending. |
| `/approve REQUEST_ID once`, `/deny REQUEST_ID` | Answer a protected-action prompt as its requester or authorized administrator. |
| `/stop` | Deny a pending approval, not a general process-stop command. |

Some Talk clients intercept leading slashes. General help/status commands also support `!status` or `bridge status`. Job controls require the exact slash forms above. Follow the approval card's explicit command instead of relying on a plain “yes.” See [events and approvals](docs/talk-events.md).

## Memory and conversation context

Recent Talk turns are stored separately from native Hermes history. Optional local SQLite memory indexes messages and reads compatible durable memories and representation cards. Raw retrieval defaults to the current room; user isolation further scopes bridge context. Topic heuristics reduce unrelated prior context but are not a privacy boundary or deletion operation.

Retrieved local context can be sent to the configured model. See [context isolation](docs/context-isolation.md) and [privacy](docs/privacy.md) for retention and removal limits.

## Media and documents

- **Images:** resolve readable copies for configured Hermes vision tools.
- **Audio:** transcribe accessible files using ffmpeg and whisper.cpp; no bundled model is assumed.
- **PDFs:** bounded `pdftotext` extraction; scanned documents need separate OCR.
- **Downloads and search:** exact-origin downloads and SSH metadata search are opt-in. Search results do not prove contents were read.

See [media backends](docs/media-backends.md) for dependencies, limits, storage, and access controls. Automatic publication of generated artifacts is not configured by the standard CLI.

## Automation and cron

Trusted schedulers can post through bearer-authenticated `POST /deliver`. The bundled `nextcloud_talk` Hermes cron plugin needs installation, explicit admission where supported, gateway configuration, and an approved restart. Installing the bridge alone does not enable it.

See [automation](docs/automation.md) for delivery fields and setup. Verify an automatic due-time run and receipt in the intended room; health or plugin listing alone is insufficient.

## Security and privacy

Use separate webhook, delivery, and administrative secrets. Restrict users, rooms, tools, host permissions, provider accounts, and network access. Prompt instructions, namespaces, and distinct profiles are not OS sandboxes. Mutually untrusted privileged assistants need separate service identities and credentials.

- [Security and vulnerability reporting](SECURITY.md)
- [Privacy and data handling](docs/privacy.md)
- [Operator policy and logging](docs/operator-policy.md)

## Troubleshooting

See [troubleshooting](docs/troubleshooting.md). Common causes include empty admission lists, mismatched secrets, unsupported Hermes CLI options, inaccessible media, or missing cron admission. Do not disable authentication or broaden tools as a diagnostic shortcut. Interrupted or ambiguous jobs need review before retrying.

## Documentation

- [Installation and deployment](docs/installation.md)
- [Configuration](docs/configuration.md)
- [Commands, events, and approvals](docs/talk-events.md)
- [Media backends](docs/media-backends.md)
- [Automation and cron](docs/automation.md)
- [Context isolation](docs/context-isolation.md)
- [Privacy](docs/privacy.md)
- [Operator policy](docs/operator-policy.md)
- [Architecture](docs/architecture.md)
- [Developer guide](docs/developer-guide.md)
- [Upgrade, backup, and rollback](docs/upgrade.md)
- [Troubleshooting](docs/troubleshooting.md)
- [AppAPI packaging](EXAPP_SUBMISSION.md)
- [Change history](CHANGELOG.md)

## Contributing and support

Read [CONTRIBUTING.md](CONTRIBUTING.md) and follow the [Code of Conduct](CODE_OF_CONDUCT.md). Use [GitHub Issues](https://github.com/robertlmann02/nextcloud-talk-hermes-bridge/issues) and the [contribution and support guidance](CONTRIBUTING.md#discuss-a-change) for reproducible bugs and questions. Include versions and sanitized diagnostics, never conversations, credentials, or private host details. Report vulnerabilities through [SECURITY.md](SECURITY.md), not a public issue.

## License

Licensed under the [MIT License](LICENSE). Preserve copyright and license notices when redistributing.

## Acknowledgments

Developed and maintained by **MannIndustries**, with thanks to the Nextcloud, Nextcloud Talk, and Hermes Agent communities. These are independent upstream projects; their names identify interoperability, not endorsement or affiliation.
