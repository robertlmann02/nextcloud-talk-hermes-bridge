# Nextcloud Talk Hermes Bridge

**Your assistant. Your conversations. Your cloud.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11–3.14](https://img.shields.io/badge/Python-3.11%E2%80%933.14-blue.svg)](.github/workflows/ci.yml)
[![CI](https://github.com/robertlmann02/nextcloud-talk-hermes-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/robertlmann02/nextcloud-talk-hermes-bridge/actions/workflows/ci.yml)

## Overview

**Intelligent AI assistance within Nextcloud Talk.**

Nextcloud Talk Hermes Bridge brings the intelligence and flexibility of Hermes Agent directly into your Nextcloud environment.

Designed for individuals, teams, and self-hosting enthusiasts, the integration provides a convenient way to communicate with AI assistants, explore information, work with documents, automate everyday tasks, and maintain meaningful conversation context through Nextcloud Talk.

By combining Hermes Agent with configurable tools, persistent memory, and connected workflows, the bridge helps transform everyday conversations into productive AI-assisted experiences.

Whether you are managing personal projects, collaborating with a team, exploring new ideas, or automating recurring activities, Nextcloud Talk Hermes Bridge is designed to make intelligent assistance more accessible.

Developed and maintained by **MannIndustries**.

**Connected. Personal. Flexible.**

## Why Nextcloud Talk Hermes Bridge?

- **Work where you already communicate.** Ask questions and follow up in a Talk conversation.
- **Choose your assistant setup.** Connect an operator-configured Hermes profile, model, and approved tools.
- **Build continuity.** Combine recent conversation context with optional persistent memory.
- **Keep deployment under your control.** Run the bridge on your own infrastructure and configure access for your users and rooms.

The project is an independent integration for Nextcloud Talk and Hermes Agent. See [Licensing and Acknowledgments](#licensing-and-acknowledgments) for attribution.

## Key Features

| Capability | What users can expect |
| --- | --- |
| Conversations and follow-ups | Scoped recent Talk context and a configured Hermes assistant. |
| Task processing | Reliable background task processing, per-room ordering, job inspection, and long-task progress notices. |
| Access and approvals | Configurable user, room, profile, and tool permissions, with requester-authorized protected-action approvals. |
| Intelligent memory | Optional compatible SQLite memory for relevant cross-session context. |
| Documents and media | Optional image access, audio transcription, and PDF document processing with configurable resource limits. |
| Scheduled notifications | Authenticated proactive text delivery and an optional Hermes cron delivery plugin. |
| Native Hermes integration | An experimental adapter with tested direct text, conversation continuity, tool execution, and native command routing. |

The standard CLI-backed bridge is the default. Optional features require the dependencies and permissions in [Configuration](#configuration). The [capability inventory](docs/native-feature-status.md) classifies available, optional, experimental, planned, and unsupported behavior and identifies the evidence behind each claim. Complete Telegram functional parity is not claimed.

## Conversation Experience

Send a natural-language request, then refine it with a follow-up: “Summarize these requirements,” followed by “Turn that into a short report.” Your administrator selects the assistant profile and model and grants the tools appropriate to the room. Longer requests can continue processing while the bridge posts progress notifications; job commands let you inspect their state.

The experimental native integration connects Talk directly to the Hermes Gateway. Its isolated integration tests demonstrate consecutive turns in the same native session, authorized tool execution, and informational commands such as `/model` and `/status`. It uses the upstream command registry and authorization rather than implementing a second assistant command system. Profile or model changes, session switching, and destructive confirmations have separate acceptance requirements; consult [native feature status](docs/native-feature-status.md) before choosing this mode.

Talk provides its own conversation experience. The [Telegram comparison](docs/telegram-parity-baseline.md) tracks functional overlap and remaining acceptance work without treating one client as a substitute for the other.

## Intelligent Memory

Intelligent memory helps assistants maintain continuity across conversations, recall relevant information, and provide more personalized assistance over time.

The standard bridge supports recent Talk context and optional compatible local SQLite retrieval. Through a compatible provider such as [Mann Memory](https://github.com/robertlmann02/hermes-local-sqlite-memory), stored preferences, project information, evidence-linked conclusions, and user or assistant representation cards can inform later conversations. The bridge reads these records; generation, review, advanced reasoning, and automated consolidation depend on the separately configured provider and its verified capabilities.

Raw-message retrieval defaults to the current room. Durable memories and representation cards may be shared within the configured namespace. Authorized cross-platform continuity requires deliberate identity linking, compatible storage, and appropriate access grants—not merely matching display names. The native Gateway's Mann Memory lifecycle has not yet been accepted by this repository's integration tests.

Read [memory and context isolation](docs/context-isolation.md) and [privacy](docs/privacy.md) for retention, scope, provider transmission, and removal controls. Mann Memory is an independent project, not an official Honcho product.

## Voice and Multimedia

- **Voice messages and audio files:** accessible recordings can be transcribed with configured ffmpeg and whisper.cpp dependencies, allowing speech-based requests through the standard bridge.
- **Images:** permitted image copies can be made available to Hermes vision tools.
- **PDFs:** extract readable text with Poppler and configurable limits. Scanned pages require a separate OCR workflow.
- **Documents and other attachments:** uploads provide metadata; content processing depends on file type, backend, permissions, and enabled tools.
- **Generated artifacts:** reusable upload and delivery components exist for custom integrations; automatic file publication is not enabled in the standard CLI path.

Voice-message transcription is distinct from continuous live voice. Spoken responses, native voice modes, incremental Talk response streaming, and ChatGPT-style real-time voice conversations are not verified connector experiences. Native mode currently handles text, not attachments. See [media setup](docs/media-backends.md) and [native multimedia status](docs/native-feature-status.md#capabilities-that-must-not-be-conflated) for precise requirements and development boundaries.

## Tools and Automation

With the appropriate tools and permissions, users can summarize documents, explore technical information, prepare reports, organize project information, generate content, review system status, or work with authorized connected services.

The standard bridge passes an explicit permitted tool selection to Hermes. Protected actions use interactive approval workflows with authenticated user authorization; arbitrary affirmative text does not grant permission. The optional SDK callback components also support clarification contracts, but these are not automatically connected to the standard CLI or native Gateway interaction path.

Trusted schedulers can send reports and alerts through authenticated delivery. The bundled Hermes cron plugin provides a separate optional delivery integration. Follow [automation setup](docs/automation.md) and verify an automatic scheduled run in the intended room. Reliable queued processing is distinct from detached native agent tasks, interruption, or automatic session resumption.

## System Requirements

- Python 3.11 or newer; CI covers Python 3.11–3.14.
- Linux/POSIX process control and filesystem locking.
- Nextcloud with Talk bot webhook support and administrator access for bot registration.
- A separately configured Hermes installation with the selected model/provider and supported transport. The default path requires `chat --query-file`, `--oneshot`, `--quiet`, `--source tool`, profiles, and toolsets.
- HTTPS routing to the webhook and outbound connectivity to Nextcloud and configured services.
- Optional media executables, memory providers, and authorized file access as needed.

Docker packages the bridge, not a preconfigured Hermes model runtime. See [installation](docs/installation.md) for AppAPI requirements and [native installation](docs/native-installation.md) for Gateway compatibility.

## Getting Started

Use a dedicated service account and configured Hermes profile. Existing deployments should follow [upgrade guidance](docs/upgrade.md).

```bash
git clone https://github.com/robertlmann02/nextcloud-talk-hermes-bridge.git
cd nextcloud-talk-hermes-bridge
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
test -e .env || (umask 077; cp .env.example .env)
```

Edit `.env` using [.env.example](.env.example). Supply your Nextcloud URL, bot secret, exact authorized actor IDs and room tokens, Hermes executable/profile, and private storage paths. Keep the example loopback binding, secure policy, restricted tools, and approval defaults. The bridge does not load `.env` automatically.

```bash
set -a
. ./.env
set +a
nextcloud-talk-hermes-bridge
```

In another terminal, check `/health` and `/ready` on the configured listener; the example uses `http://127.0.0.1:8788`. Register the bot with your HTTPS `/hook` URL and matching secret, add it to an allowed room, and send a message as an authorized user. Confirm a real assistant reply: endpoint health alone does not test model credentials or Talk delivery.

The [installation guide](docs/installation.md) covers source, systemd, Docker, AppAPI, and the complete connection checklist. Preserve quotes in environment values containing spaces, JSON, or shell metacharacters.

## Configuration

Start with [.env.example](.env.example), then review:

- [Settings and resource limits](docs/configuration.md).
- [User, room, profile, and tool permissions](docs/operator-policy.md).
- [Media dependencies and file access](docs/media-backends.md).
- [Memory scope and isolation](docs/context-isolation.md).
- [Scheduling and proactive delivery](docs/automation.md).
- [Experimental native Gateway setup](docs/native-installation.md).
- [Optional Team Mode (experimental): specialist drafts, explicit activation with `TALK_TEAM_MODE=1`, and rollback](docs/team-mode.md#enable-team-mode-explicitly). Disabled by default.

The default examples use `web,vision` tools with YOLO and hook acceptance off. Adding tools or skills changes the assistant's capabilities and access; review grants before enabling them. A profile is configuration isolation, not an operating-system sandbox.

## Commands

These commands describe the **standard CLI-backed bridge**. Native mode uses the separately documented [upstream command admission](docs/native-feature-status.md#commands-sessions-models-and-profiles).

| Command | Purpose |
| --- | --- |
| `/help`, `/features` | Show command and capability help. |
| `/status`, `/report`, `/version` | Show bridge configuration/status and version. |
| `/memory`, `/tools` | Show configuration summaries. |
| `/reset`, `/new` | Reset scoped short-term Talk context; durable memory and native sessions are separate. |
| `/jobs`, `/job JOB_ID` | Inspect permitted jobs in the room. |
| `/cancel JOB_ID` | Request cancellation and inspect the resulting state before retrying. |
| `/queue` | Explain long-task timeout settings. |
| `/voice`, `/files`, `/send` | Show media/delivery guidance; these do not switch voice mode or send files. |
| `/approve REQUEST_ID once`, `/deny REQUEST_ID` | Answer a protected-action prompt with the required authorization. |
| `/stop` | Deny a pending approval; not a general process-stop command. |

Some clients intercept leading slashes. General help/status commands also accept forms such as `!status` or `bridge status`; job controls require their documented slash forms. Follow approval prompts exactly. See [commands, events, and approvals](docs/talk-events.md).

## Security and Privacy

Configure separate webhook, delivery, and administrator secrets; restrict users, rooms, tools, host permissions, and provider accounts. Keep listeners behind HTTPS and set their binding explicitly. Secure policy denies access when admission lists are empty.

Self-hosting controls deployment and bridge storage, not the location of external model or tool processing. Conversation context, retrieved memory, and permitted documents may be sent to configured providers. Messages and approval prompts are visible to room participants. Namespaces, prompts, and profiles do not isolate mutually untrusted privileged users at the OS level.

See [security and private vulnerability reporting](SECURITY.md), [privacy and retention](docs/privacy.md), and [operator policy](docs/operator-policy.md) for the full boundaries. Share only sanitized diagnostics.

## Architecture

The standard path authenticates incoming Talk events, applies policy, queues work, builds scoped context, invokes the configured Hermes CLI, and delivers signed replies. The optional native adapter routes authorized text to the Hermes Gateway instead. Processing-status reactions are independently configurable on both paths.

```mermaid
flowchart LR
    Talk[Nextcloud Talk] --> Access[Authentication and access policy]
    Access --> Queue[Queue and task tracking]
    Queue --> CLI[Standard Hermes CLI integration]
    Queue --> Native[Optional native Gateway adapter]
    CLI --> Reply[Signed Talk replies]
    Native --> Reply
    Reply --> Talk
    Scheduler[Configured scheduler] --> Delivery[Authenticated proactive delivery]
    Delivery --> Talk
```

See [architecture](docs/architecture.md) for execution, storage, receipts, and callback boundaries. SDK and artifact components are separate integration surfaces, not automatic additions to either path.

## Documentation

| Audience | Guides |
| --- | --- |
| Users | [Conversation experience](#conversation-experience), [commands](#commands), [voice and multimedia](#voice-and-multimedia). |
| Administrators | [Installation](docs/installation.md), [configuration](docs/configuration.md), [permissions](docs/operator-policy.md), [memory](docs/context-isolation.md), [media](docs/media-backends.md), [automation](docs/automation.md), [privacy](docs/privacy.md), [upgrades](docs/upgrade.md), [troubleshooting](docs/troubleshooting.md). |
| Developers | [Developer guide](docs/developer-guide.md), [architecture](docs/architecture.md), [native installation](docs/native-installation.md), [capability evidence](docs/native-feature-status.md), [Telegram comparison](docs/telegram-parity-baseline.md), [events](docs/talk-events.md), [AppAPI packaging](EXAPP_SUBMISSION.md), [documentation style guide](docs/documentation-style-guide.md). |

See [CHANGELOG.md](CHANGELOG.md) for versioned changes.

## Roadmap

Future work focuses on live-provider and Talk-client acceptance for native mode, safe native interactive controls, richer media and artifact delivery, streaming presentation, background completion, and verified memory lifecycle integration. Continuous live voice remains a separate research and development direction, not an available conversation mode. Priorities and scope may evolve; see the [capability inventory](docs/native-feature-status.md) for current evidence.

## Community and Contributions

Questions, reproducible bug reports, and thoughtful proposals are welcome through [GitHub Issues](https://github.com/robertlmann02/nextcloud-talk-hermes-bridge/issues). Read [CONTRIBUTING.md](CONTRIBUTING.md), the [Code of Conduct](CODE_OF_CONDUCT.md), and the [documentation standards](docs/documentation-style-guide.md). Report vulnerabilities privately through [SECURITY.md](SECURITY.md).

## Support Development

You can support the project by sharing feedback, improving documentation, testing supported configurations, contributing fixes, or using the repository's [sponsorship options](.github/FUNDING.yml). Contributions of every size help make the integration more useful and accessible.

## Licensing and Acknowledgments

Nextcloud Talk Hermes Bridge is developed and maintained by **MannIndustries** and licensed under the [MIT License](LICENSE). Preserve Robert Mann's copyright, legitimate author and contributor attribution, and applicable upstream license notices.

Thanks to the Nextcloud, Nextcloud Talk, Hermes Agent, and compatible memory-provider communities. This project is independent and is not officially affiliated with or endorsed by Nextcloud, Nous Research, Honcho, Plastic Labs, or other upstream organizations. Their names identify interoperability and attribution, not sponsorship or endorsement.

## Final answers in Talk

The CLI bridge now requires Hermes `--format stream-json`. It reads one successful result rather than forwarding console output. The CLI bridge posts a short status after three minutes and every three minutes thereafter by default. Set `TALK_PROGRESS_NOTICES=0` for silent waits. The example configuration enables 👀 while processing and ✅ on success (`TALK_PROCESSING_REACTIONS=1`); existing installations must opt in to reactions. Approval requests and failures still appear. An invalid result never falls back to raw output; check job status before retrying. For a quiet upgrade, clear `TALK_RECEIVED_REACTION` and set `TALK_PROCESSING_REACTIONS=0`. These switches do not change proactive deliveries or the native SDK transport.
