# Context isolation and fresh topics

[Back to README](../README.md) · [Configuration](configuration.md) · [Privacy](privacy.md)

The bridge prioritizes the current request and supplies bounded recent context
and permitted local memory. Topic heuristics reduce unrelated prior context;
they do not change access permissions.

## Short-term room context

Standalone greetings and independent requests, such as “check the service” or
“is the website online?”, omit prior working state and recent turns.

Explicit references such as “make it shorter”, “check that service again”,
“continue”, and “the previous version” retain context. Short acknowledgements
and ambiguous fragments conservatively retain it too.

Appending a fresh request clears the old topic and assistant reply from working
state. Subsequent follow-ups replay turns starting at the newest fresh user
request, without deleting stored history. See the [developer guide](developer-guide.md#context-implementation)
for packet construction and replay details.

## Local memory retrieval

- Search uses a bounded set of meaningful terms that must co-occur. This favors
  relevant matches but can miss paraphrases.
- A failed search does **not** fall back to unrelated latest indexed messages.
  Ordinary follow-ups use the bounded short-term room context instead.
- Greetings do not retrieve raw messages or conclusions from earlier tasks.
- Raw messages stay scoped to the current Talk room by default. Room-specific
  conclusions are likewise isolated; namespace-wide conclusions, active durable
  memories, and representation cards remain available in their namespace.
- `TALK_MEMORY_RETRIEVAL_SCOPE=workspace` deliberately permits cross-room indexed
  retrieval, but never cross-namespace retrieval.

These are deterministic English heuristics, not semantic topic detection or an
authorization boundary. Ambiguous fragments can retain context, explicit
references can refer to older work, and conjunctive search can miss paraphrases.
Consult the relevant source or history for older wording. Suppression does not erase archived
turns, modify durable memories, or remove history already replayed by a resumed
Hermes session. `/reset` and `/new` clear only current scoped bridge history and
working state, not a native resumed session or durable memory. A reset command
exchange can create new history turns. See [privacy and removal](privacy.md#retention-and-removal).
