# Context isolation and fresh topics

[Back to README](../README.md) · [Configuration](configuration.md) · [Privacy](privacy.md)

The newest user message controls the task. The context packet retains its
priority instructions, assistant identity, and room key before any local memory;
large memory results are truncated to the remaining packet budget.

## Short-term room context

Standalone greetings (including “let’s try again, hello”) and standalone requests
such as “check the service” or “is the website online?” omit old working state and
recent turns. No device, person, business, or profile allowlist is used.

Explicit references such as “make it shorter”, “check that service again”,
“continue”, and “the previous version” retain context. Short acknowledgements
and ambiguous fragments conservatively retain it too. Matching uses word
boundaries, so `it` inside `website` is not a follow-up signal.

Appending a fresh request clears the old topic and assistant reply from working
state. Subsequent follow-ups replay turns starting at the newest fresh user
request, without deleting the stored history. An empty current message preserves
the existing context behavior. `include_history=False` still omits turn replay
for resumed Hermes sessions, but does not override fresh-topic suppression of
working state.

## Local memory retrieval

- English conversational stopwords and common lookup scaffolding are removed.
  Up to eight unique meaningful terms must co-occur (FTS prefix `AND`, not broad
  `OR`). Single-term lookup and two-character identifiers such as `IP` still work.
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
Use source/history tools for older wording. Suppression does not erase archived
turns, modify durable memories, or remove history already replayed by a resumed
Hermes session. `/reset` and `/new` clear only current scoped bridge history and
working state, not a native resumed session or durable memory. A reset command
exchange can create new history turns. See [privacy and removal](privacy.md#retention-and-removal).
