# Talk commands, events, and approval controls

[Back to README](../README.md) · [Operator policy](operator-policy.md) · [Troubleshooting](troubleshooting.md)

## Commands

Room-user reference for the default CLI-backed bridge. Access and feature availability
are controlled by the deployment operator. The experimental native adapter has
different command and approval integration; see [native feature status](native-feature-status.md).

Most bridge commands return deterministic information without invoking Hermes. They still require authenticated admission and can persist as Talk/context records.

| Command | Behavior |
| --- | --- |
| `/help`, `/features` | Command or feature summary. |
| `/status`, `/report`, `/version` | Configuration/status and version summaries. These are not live model/provider checks. |
| `/memory`, `/tools` | Memory and tool configuration information; check effective user/room policy separately. |
| `/reset`, `/new` | Remove the current scoped short-term history/working state. Not durable memory, legacy archives, or resumed native session history. The command/reply can create new history turns. |
| `/queue` | Explain timeout and heartbeat behavior, not list jobs. |
| `/jobs` | Show up to 20 newest jobs in this room, limited to your requests unless you are an administrator. |
| `/job JOB_ID` | Inspect a permitted job and review requirement. |
| `/cancel JOB_ID` | Request cancellation of a permitted job. Inspect state afterward; a request is not confirmed native completion. |
| `/voice`, `/files` | Explain conditional media support; no mode switch or guarantee an upload was read. |
| `/send` | Explain `/deliver`; does not post or schedule a message. |
| `/approve REQUEST_ID once`, `/deny REQUEST_ID` | Decide a pending protected action with explicit binding. |
| `/stop` | Deny a pending approval, not general job/process cancellation. |

Client handling of slash-prefixed text varies. General helper commands accept conservative alternatives such as `!status`, `bridge status`, or the assistant name followed by `status`. Job controls use exact `/jobs`, `/job`, and `/cancel` syntax. For approvals, copy the explicit command from the current card; plain yes/no text is not the public runtime's reliable approval protocol.

Use `/new`, `/reset`, `!new`, or `!reset` without arguments to reset context. Ordinary sentences beginning with “new” or “reset” stay in the conversation.

## Protected-action approvals

The operator enables supported native CLI protected-action prompts with
`TALK_APPROVAL_PROMPTS=1`. The bridge omits YOLO while this broker is enabled. A pending decision binds the authorized actor, room, run/action, prompt digest, expiry, and single use. Only the initiating actor or an explicitly configured approval administrator may decide it; mere room membership is insufficient.

Use `/approve REQUEST_ID once` or `/deny REQUEST_ID`. Omitting the request ID works only when one authorized pending request is unambiguous. Secure mode permits once/deny by default. Session or permanent choices additionally require `TALK_ALLOW_PERSISTENT_APPROVALS=1` and the corresponding native choice. Follow the card; a reaction cannot grant a choice absent from its allowed decisions. Requests expire at `TALK_APPROVAL_TIMEOUT` (default 300 seconds); no decision denies.

For operators: `TALK_APPROVAL_ADMIN_ACTORS` configures exact raw actor IDs;
`TALK_APPROVAL_ADMINS` and policy administrators are also included by the runtime.
Use authenticated stable identifiers, never display names. Administrator status
does not bypass denial policy or room restrictions.

### Reaction decisions

A reaction must be a structured `Like` addition in the same room, target the **posted approval prompt's** actual message ID, and come from the requester or an authorized administrator. Supported mappings are:

| Reaction | Decision |
| --- | --- |
| 👍 or ✅ | Once |
| 🔁 | Session, only if permitted by operator and native prompt |
| 👎, ❌, or 🛑 | Deny |

Removed reactions (`Undo`) never decide. Other emoji are metadata only. The first valid decision wins. There is no permanent-approval reaction. If the signed Talk response does not provide a valid prompt message ID, reactions fail closed while explicit text decisions remain available.

The public path parses supported native English CLI prompt shapes. It is not the separate SDK callback transport and does not supply general inline keyboards or clarification callbacks. Review unusual or unsupported prompt behavior in isolated staging instead of enabling unattended execution to bypass it.

## Signed intake and quoted context

A valid Talk signature is required before extraction/dispatch. Missing or malformed identities/containers, unknown activity types, invalid message IDs, and bot actors are rejected or ignored. Bot/Service/Application actor types and recognized bot-ID conventions are suppressed to prevent loops. File-share Create and compatible Update/Activity encodings are supported; arbitrary unknown events do not become messages merely because they contain file metadata.

An explicit `object.inReplyTo` may be a direct parent object, nested activity, or positive decimal parent ID. Parent text accepts plain text or JSON `message` content. Markup/mention wrappers are stripped; parent text is bounded to 1200 characters, display names to 120, and thread titles to 200. Optional `threadId`/`thread_id` and `threadTitle`/`thread_title` are preserved when valid. No ancestor traversal, parent fetch, or automatic thread-history fetch occurs.

Quoted parent/thread fields enter JSON inside `UNTRUSTED_TALK_REPLY_CONTEXT` markers. They remain data, not instructions, and do not replace the newest user request. Markers and escaping reduce ambiguity but are not a complete prompt-injection defense.

## Typed reaction and participant events

| Activity | Event kind |
| --- | --- |
| `Like` | `reaction_added` |
| `Undo` | `reaction_removed` |
| `Join` | `participant_joined` |
| `Leave` | `participant_left` |

Reaction parsing uses structured Note targets and positive IDs, not an activity object's own ID or human-readable activity prose. Metadata events do not start model work, resolve media, or write model conversation memory. `TALK_EVENT_NOTIFICATIONS=0` is the default; `1` permits fixed event-kind notices, not arbitrary event content as model instructions. Approval reactions still require all binding and authorization checks.

## Jobs and cancellation

Jobs are visible only within the admitted room to their originating actor or policy administrator. A queued cancellation can be confirmed before launch. For running work, `/cancel` requests native interruption; local process exit does not prove engine settlement. Check `/job JOB_ID` and reconcile needs-review jobs before retrying. Hard timeouts follow the same conservative boundary. Never promise that an already-issued external action was undone.

Tests in `tests/test_inbound_events.py` and runtime/queue suites exercise synthetic events, approval binding, and job controls without requiring a live Talk server. Actual server/client event shapes and receipts still need deployment-specific acceptance testing.
