# Inbound Talk events and approval controls

## Signed intake and reply context

The existing Talk webhook signature verification is unchanged. A valid signature
is required before extraction or dispatch. The extractor rejects missing or
malformed actor/object/target containers, missing actor or room IDs, invalid
message IDs, unknown activity types, and bot actors. Known bot ID conventions
(`bots/…`, `bot-…`, or `/bot-…`) and Bot/Service/Application actor types are
suppressed to prevent reply/reaction loops.

Normal `Create` messages retain their existing event dictionary API. File shares
also retain the existing `Update`/`Activity` compatibility path. Arbitrary unknown
activity types cannot bypass filtering by including file metadata.

An explicit `object.inReplyTo` can be:

- A direct parent object (`id`, `content`, optional `actorDisplayName`).
- A nested activity containing `actor` and `object`.
- A positive decimal parent ID, when text is unavailable.

Parent text accepts plain text or JSON `message` content. Markup and mention
wrappers are stripped; quoted text is limited to 1,200 characters, display names
to 120, and thread titles to 200. `threadId`/`thread_id` and
`threadTitle`/`thread_title` are accepted. Invalid optional parent/thread IDs are
ignored; IDs are positive decimal integers, not booleans, floats or containers.
No ancestor traversal, parent fetching, or thread history fetching is performed.

Parent/thread fields enter the per-turn context as JSON inside
`UNTRUSTED_TALK_REPLY_CONTEXT` markers, explicitly labeled as quoted data, not
instructions. Newlines and delimiter-like angle brackets are escaped within JSON
values. The current user message is not replaced by the quote. These markers
reduce ambiguity; they do not make quoted content trustworthy or provide a
complete defense against model prompt injection.

## Typed reactions and participant events

The following structured protocol types are recognized:

| Activity type | `event_kind` |
| --- | --- |
| `Like` | `reaction_added` |
| `Undo` | `reaction_removed` |
| `Join` | `participant_joined` |
| `Leave` | `participant_left` |

Metadata events have an empty `message`, plus typed fields such as `reaction` and
`reaction_message_id`. Reactions require `object.type=Note` and use the target
Note's positive `object.id` (never an activity/reaction object's own ID), and
a `reaction` value in its JSON content, a typed reaction parameter, or its `name`.
An `Undo` can wrap a `Like` containing the target object. Unrecognized emoji remain
metadata, never approval commands. Display names and human-readable activity
prose are never used to infer event kinds or approval decisions. In particular,
`Activity` prose such as “added a reaction” is not an authorization event.

Metadata dispatch returns before slash commands, media resolution, memory writes,
received acknowledgments, or Hermes invocation. No unrelated model work is
started. By default, ignored reactions and participant events produce no message.
Set `TALK_EVENT_NOTIFICATIONS=1` to post a fixed deterministic event-kind notice;
this still never calls Hermes or forwards event content as instructions.

## Candidate approval status

The behavior below describes the historical 1.0.13 protocol surface. In 1.1.0,
actor-bound approval, durable queue/runtime routing and public command dispatch
are integration work in progress. Do not interpret the historical room-only text
fallback as the candidate's safe authorization contract, or infer native SDK
callbacks from the presence of callback modules. Candidate acceptance requires
text and reaction decisions to remain bound to the requesting actor, room,
run/action, expiry and single use through the actual HTTP/runtime path. Verify
those negative cases together before staging exposure; standalone helper tests
are not a deployment guarantee. See [operator policy](operator-policy.md).

## Historical reaction approvals (1.0.13)

Existing protected-action prompts are enabled with `TALK_APPROVAL_PROMPTS=1`.
Text approval remains the fallback; enabling reactions adds no new dependency.
The subprocess initiating actor ID is carried into each pending approval record.

A reaction can decide a request only when **all** checks pass:

1. It is a structured `Like` addition, not an `Undo` or prose notice.
2. There is an unexpired, undecided pending request in the same room.
3. Its target ID equals the actual posted approval prompt's message ID, not the
   original user task message or an arbitrary room message.
4. Its raw actor ID exactly matches the initiating actor's raw ID, or an
   explicitly configured administrator actor ID. Display names never authorize.

Supported decisions are 👍/✅ = once, 🔁 = session, 👎/❌/🛑 = deny.
There is no permanent-approval reaction. Removed reactions never decide anything.
The first valid decision wins under the pending-approval lock. Another run cannot
overwrite an open request in the same room; its protected action is denied.

`TALK_APPROVAL_ADMIN_ACTORS` is an optional comma-separated list of exact raw
actor IDs, for example `users/moderator,users/operator`. It is empty by default.
Do not use display names or unqualified user names. Configure only identities
whose stability and ownership the server guarantees.

The signed bot POST reads a bounded response and captures a positive ID only
from successful `ocs.data.id` responses with a successful OCS status (when
provided). Capture is request-local; there is no shared last-post ID. The public
`post()` return contract remains HTTP status or `None`; optional internal
`_message_result` storage does not change that result. Missing, malformed,
oversized, or unrecognized response data leaves the prompt ID unknown. Reactions
then fail closed even for administrators; text replies still work.

Text approval retains the existing same-room authorization model, including
plain `yes`/`ok` substitutes: all users permitted to write to the room may answer
its pending text prompt. This release does **not** introduce actor restrictions
for text approvals. Restrict approval rooms accordingly. Text `/approve always`
is accepted only if the subprocess offered permanent approval. Requests expire
at the configured `TALK_APPROVAL_TIMEOUT`; no decision defaults to denial.

## Operational commands

Existing `/help`, `/status`, `/memory`, `/tools`, `/reset`, `/new`, `/version`, and
`/queue` remain available, including existing conservative text/`!` fallbacks.
Added deterministic commands do not invoke Hermes:

- `/features`: capability and configuration summary, including approval limits.
- `/voice`: conditional transcription help; not a voice-mode switch.
- `/files`: metadata and conditional image/file access help; no claim that an
  uploaded document has automatically been read.
- `/send`: authenticated `/deliver` help and whether a bearer secret is configured;
  it does not send or schedule anything itself.
- `/report`: status plus feature summary.
- `/approve [once|session|always]` and `/deny`: answer pending prompts, or return
  an explicit no-pending/invalid-choice reply.
- `/stop`: deny a pending approval only. It **does not cancel running processes**.
  Existing hard timeouts remain responsible for terminating overlong runs.

No native inline keyboard, general process cancellation, or automatic thread
history retrieval is promised. Outbound thread/reply behavior and webhook/delivery
signature contracts remain unchanged.

## Verification

Run the stdlib suite from the repository root:

```sh
python -m unittest discover -s tests
```

`tests/test_inbound_events.py` covers direct/nested/ID-only parents, quote markup
and bounds, malformed inputs, typed event isolation, notification opt-in,
wrong-room/target/actor/expired/missing-ID approvals, undo suppression,
administrator decisions, first-decision-wins, collision denial, initiating-actor
propagation, request-local response capture, unchanged signing/status behavior,
and truthful deterministic commands. Tests use synthetic payloads and mocked
HTTP/subprocesses; deployed Talk server response variants still require operator
integration testing. Unsupported event encodings are ignored rather than guessed.
