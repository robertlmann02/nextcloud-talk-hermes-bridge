# Documentation and Branding Standards

These standards apply to Nextcloud Talk Hermes Bridge documentation, examples, metadata, release notes, help text, diagrams, and contributor-facing material.

## Product identity

- Official product name: **Nextcloud Talk Hermes Bridge**.
- Developer and maintainer: **MannIndustries**.
- Primary slogan: **Your assistant. Your conversations. Your cloud.**
- Positioning: **Intelligent AI assistance within Nextcloud Talk.**
- Secondary slogan: **Connected. Personal. Flexible.**
- License: **MIT**. Preserve legitimate author attribution, Robert Mann's copyright, contributor credits, and upstream notices.

Identify this as an independent integration for Nextcloud Talk and Hermes Agent. Do not imply affiliation with or endorsement by Nextcloud, Nous Research, Honcho, Plastic Labs, or other upstream organizations. Mann Memory is an independent compatible provider, not an official Honcho product. Keep established API, environment-variable, package, and distribution identifiers intact.

## Tone and terminology

Write clear professional English for prospective users first. Lead with the task and benefit; explain implementation in the appropriate technical guide. Be welcoming, specific, concise, and factual. Avoid defensive language, internal engineering commentary, exaggerated claims, and comparisons that present Talk as an inferior client.

| User-facing wording | Technical detail belongs in |
| --- | --- |
| Secure message processing | Authentication/signature implementation. |
| Configurable access and tool permissions | Policy intersections and grant semantics. |
| Interactive approval workflows with authenticated user authorization | Requester, action, run, prompt, and expiry binding. |
| Reliable background task processing | Queue persistence, leases, deduplication, and recovery. |
| PDF document processing with configurable resource limits | Extractor, page, byte, time, and text limits. |
| Scheduled automation and proactive notifications | Scheduler admission, routing, and delivery receipts. |

These expressions must not obscure security requirements. In developer guides, use exact technical terminology, including prevention of unintended automated message loops. Distinguish a progress notice from typing, token streaming, and task completion.

## Feature verification

Every new or materially changed claim needs inspected source plus relevant exercised behavior. Record the source revision, execution path, test or acceptance procedure, and boundaries in the existing capability documentation. Source presence, help output, a healthy endpoint, or a registered plugin alone is not workflow acceptance.

Use these classifications consistently:

- **Available:** implemented and exercised for the named path; state when evidence is isolated rather than live.
- **Optional:** requires documented dependencies, configuration, or permissions; identify untested provider/client steps.
- **Experimental:** opt-in implementation with incomplete compatibility or end-to-end acceptance.
- **Planned:** proposed future work, not a shipping promise.
- **Unsupported:** absent, refused, or not connected on the named path.

Differentiate standard CLI, native Gateway, and SDK/custom integration surfaces. Do not transfer evidence between them. Distinguish mocks, loopback protocol fixtures, actual model-provider calls, actual server receipts, and standard-client acceptance. Document skipped and unavailable tests honestly. Never infer complete Telegram parity, advanced memory reasoning, cross-platform identity linking, or real-time voice from matching names or code alone.

Voice messages and transcription are not continuous live voice. Generated-file helpers are not automatic artifact delivery. Provider-specific review, consolidation, and representation generation are not bridge features unless exercised through that path. Native command admission is not proof of command completion.

## Audience and organization

- **Users:** product overview, everyday interaction, getting started, commands, voice, and media.
- **Administrators:** deployment, configuration, access, security, privacy, memory providers, automation, upgrades, and troubleshooting.
- **Developers:** architecture, adapters, Gateway/SDK interfaces, events, storage, testing, compatibility, and migrations.

Keep the README an inviting product entry point with an overview, benefits, capabilities, and links. Preserve its approved introduction, slogans, maintainer identity, and professional tone unless there is a clear documented reason to change them. Update the relevant existing section when functionality changes instead of appending repetitive implementation notes. Keep one authoritative explanation of each requirement and link to it. Avoid duplicate headings, warnings, and competing setup procedures. Put experimental voice or adapter design details in dedicated developer documentation, not the primary conversation introduction.

## Examples and privacy

Use neutral reserved values: `nextcloud.example.com`, `bridge.example.com`, `example-user`, `example-room-token`, and `/home/example-user`. Use obviously synthetic credentials and local-only fixture identities. Do not include personal assistants, family members, employers, customers, personal workflows, private domains/hosts/IPs, real usernames, room identifiers, conversations, memory exports, or unredacted diagnostics. Legitimate authorship and project account URLs are exceptions, not permission to publish deployment information.

Review screenshots, binaries, archives, configuration, comments, and attachments as well as prose. Scan the complete publication tree for secrets and private identifiers. Report suspected historical exposure privately; do not repeat sensitive values in public fixes. Rotation of exposed credentials and any history rewrite require separately scoped action. Preserve historical signed assets; never silently rebuild or edit them for prose changes.

## Security disclosures

Explain material authorization, retention, provider-transmission, shared-room, and host-access boundaries accurately. Self-hosting does not guarantee local model processing. Profiles and namespaces are not OS sandboxes. An authenticated webhook does not independently authorize every participant or tool. State configuration requirements where users set up the feature, with one link to the detailed policy. Do not remove important limitations to improve marketing language.

## Release notes

Group factual changes under Added, Changed, Fixed, Security, Deprecated, or Removed as applicable. Describe user impact and compatibility rather than private deployments or internal task phases. Preserve historical versions, dates, facts, and attribution. Record current documentation work within the existing applicable version without inventing a release or changing version numbers. Source publication, software release, image publication, App Store submission, and production deployment are separate actions.

## Review and automated checks

Run `python scripts/check_documentation.py` and the relevant tests before publication. The lightweight gate checks required documentation, local links and anchors, duplicate headings, formatting, naming, and conservative privacy/credential patterns. CI also runs dedicated secret scanning. These checks supplement human review; they cannot prove a feature works or guarantee absence of private information.

Review the complete diff, verify examples against actual configuration parsing and behavior, preserve security disclosures, and inspect the published revision. When editing metadata, read back the actual GitHub description, topics, and website; never use private infrastructure as the public website. Do not change runtime behavior solely for editorial consistency.
