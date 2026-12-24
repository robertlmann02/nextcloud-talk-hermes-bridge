# Team Mode

Team Mode prepares coordinated specialist drafts in a Nextcloud Talk conversation. Its initial workflow gives a release researcher the brief, then passes the research to a website editor and social writer. The output is material for human review—not a published website, sent campaign, or production change.

**Experimental and default-off.** This guide describes the opt-in implementation under development. Configuration parsing can be validated locally; that does not establish provider compatibility, live Talk receipt, or production readiness. Do not activate it on an existing production bridge as part of this setup.

## Scope and boundaries

- Keep the existing single-assistant experience when `TALK_TEAM_MODE=0`.
- Grant Team Mode access explicitly for a site, Hermes profile, authenticated actor, room, and project. A shared room or matching display name is not authorization.
- Prepare research, website copy, and social post drafts with dependency handoffs. Research must identify primary sources, dates, uncertainty, and unsupported claims.
- Configure specialist instructions and responsibilities on the operator side, not through incoming messages or source pages.
- Keep concurrency at one by default for small hosts, including Raspberry Pi deployments. Bound assignments, model calls, turns, time, and output.
- Do not enable publishing, email sending, calendar mutation, outbound calls, shell execution, live website edits, or destructive actions. This initial configuration permits drafts only.

The Team Mode switch is separate from the experimental native Gateway transport. Reusing native Hermes execution or Kanban does not imply that every Gateway feature is connected. See [native feature status](native-feature-status.md) for the transport's separate evidence.

## Specialist roster

The requested product roster covers eleven responsibilities:

| Specialist responsibility | Configuration ID | Intended work; external actions are not granted |
| --- | --- | --- |
| Software engineering | `developer` | Implementation proposals and code drafts. |
| Code review/testing | `reviewer` | Correctness, maintainability, security review and test plans; no test execution. |
| Research/fact-checking | `release-researcher` | Primary-source evidence and factual handoffs. |
| Website editing | `website-editor` | Website and release-page copy drafts. |
| Technical documentation/content | `technical-writer` | Technical and user-facing documentation drafts. |
| Social media | `social-writer` | Attributed social post drafts. |
| Email and calendar | `email-calendar` | Reply drafts and proposed scheduling; no sending or calendar mutation. |
| Business development | `business-development` | Research and outreach drafts; no contacting prospects. |
| Reception and voice | `reception-voice` | Reception plans, voice scripts and supplied call-summary drafts; no answering or placing calls. |
| Documents and contracts | `document-contracts` | Document preparation and issues for qualified human review; no signing or submission. |
| System administration | `sysadmin` | Operational plans and change proposals; no command execution or probing. |

All eleven responsibility IDs above are supported. Five additional existing IDs remain compatible: `project-manager`, `qa-analyst`, `security-reviewer`, `content-editor`, and `support-writer` (sixteen selectable IDs total). Unknown IDs are rejected. The bundled example explicitly lists the eleven primary IDs; omitted overrides retain their safe defaults.

## Safe configuration

Start with [the example JSON](examples/team-mode.json). It contains synthetic identities, an unusable placeholder model, and generic absolute paths. It does not enable Team Mode by itself: the environment switch is the activation gate. There is no `enabled`, `publish`, `send`, OAuth, or scheduler field in this JSON schema; unknown top-level fields are rejected.

```dotenv
TALK_TEAM_MODE=0
# TALK_TEAM_CONFIG_FILE=/home/example-user/.config/nextcloud-talk-hermes-bridge/team-mode.json
# TALK_TEAM_CONFIG='{}'
```

While disabled, the parser does not read the optional JSON configuration. When enabled, `TALK_TEAM_CONFIG_FILE` takes precedence over inline `TALK_TEAM_CONFIG`. The bridge does not automatically source `.env`; use your existing deployment's environment mechanism.

### Enable Team Mode explicitly

1. Copy [the example JSON](examples/team-mode.json) to a private configuration file. Replace the synthetic site, profile, actor, room, project, model and runtime paths with values for an authorized isolated test deployment.
2. Install and verify the [runtime prerequisites](#runtime-prerequisites), including the compatible memory provider, and retain the draft-only permissions and conservative limits.
3. Set these values in that test bridge service's existing environment source:

   ```dotenv
   TALK_TEAM_MODE=1
   TALK_TEAM_CONFIG_FILE=/home/example-user/.config/nextcloud-talk-hermes-bridge/team-mode.json
   ```

4. Restart only that test bridge using its existing deployment procedure. Complete the [isolated acceptance checklist](#isolated-acceptance-checklist), then use `/team` and an explicitly granted project command to inspect the result.
5. To return to the standard single-assistant route, set `TALK_TEAM_MODE=0` and follow [disable and roll back](#disable-and-roll-back). Existing work and retained records require separate review.

These are opt-in instructions, not production activation. Merely copying the example or setting the switch without valid runtime, model and authorization settings is not a working setup.

### Identity and runtime settings

| Field | Requirement |
| --- | --- |
| `site` | Match `NEXTCLOUD_URL` with its trailing slash removed. |
| `profile` | Match `HERMES_PROFILE`; default profile is `default`. |
| `grants` | Nonempty list of exact `actor`, `room`, and `project` triples. Use the stable authenticated actor ID, not the display name. |
| `project` within a grant | One to eighty letters, digits, underscores, or hyphens. |
| `models` | Explicit nonempty model allowlist. Replace the example model with one verified through the intended runtime. |
| `model` | Must belong to `models`; defaults to the first entry. |
| `runtime_root` | Absolute path to the separately installed, compatible Hermes source tree. |
| `python_executable` | Absolute path to that runtime's Python interpreter. |
| `profile_home` | Absolute path to the authorized Hermes profile home. |

Existing bridge access checks remain prerequisites; a Team Mode grant cannot broaden them. Each selected specialist's tools must be a subset of the authenticated bridge route's effective toolsets; a role cannot re-enable a per-user or per-room denied tool. Keep policy, storage, runtime paths, and model credentials separate from public examples. Do not copy another assistant's profile or credentials to make a test pass.

### Resource limits

These values are accepted by the inspected configuration parser. Worker enforcement and actual provider usage must also be exercised before operational acceptance.

| Field | Example/default | Accepted range |
| --- | --- | --- |
| `concurrency` | 1 | 1–3 |
| `max_assignments` | 8 | 1–32 |
| `max_calls` | 6 | 1–24 |
| `max_turns` | 3 | 1–8 |
| `timeout_seconds` | 120 | 1–600 |
| `wallclock_seconds` | 600 | 1–3600 |
| `max_output_chars` | 12000 | 1–16000 |
| `max_tokens` | 4000 | 1–8000 |
| `token_budget` | 2000000 | 1–10000000 |

The controller counts `max_calls` per specialist-worker admission, not per individual provider request within that worker. `max_turns` also bounds actual provider sends through an installed-runtime-checked HTTPX transport fence; internal retries, probes and auxiliary model sends cannot silently add calls. Full serialized requests are checked before transport, including native instructions, schemas, bounded specialist recall (8,000 characters) and shared facts (2,000 characters). Reservations include protocol/context overhead and output allowance, remain consumed after uncertainty, and are conservative byte-based admission units rather than exact BPE measurements. Actual output caps are checked on provider requests. The progress display's actual token total comes from completed worker usage, so it is not a complete bill for failed or cancelled requests. These are not currency-denominated spending caps; non-model web-service charges are outside the allowance. Retain external account limits. Concurrency limits simultaneous assignments; a release's roles execute in dependency order, sequentially within that assignment. Do not increase concurrency merely because all eleven specialists are configured.

### Role overrides

Each supported role accepts `instructions`, `responsibilities`, `tools`, `permissions`, `memory_scope`, and optional `model`. A nonempty role model must belong to the operator's top-level `models` allowlist; omission or an empty string uses the top-level model. Incoming preferences cannot select a model. Only `[]` and `["web"]` are accepted tool selections; `permissions` must be `["draft"]`, and `memory_scope` must be `"specialist"` (no arbitrary namespace names). The researcher defaults to web tools; other roles default to no tools. Keep drafting roles tool-free unless a separately reviewed requirement justifies read-only research access.

See the [Team Mode design notes](team-mode-research.md) for architecture and integration boundaries. Team Mode has no additional collaboration-service subscription dependency. External OAuth/MCP connectors are not implemented, and the example contains no invented OAuth fields or scopes.

### Runtime prerequisites

The inspected worker embeds native `AIAgent`; it does not launch the Hermes CLI or attach to a shared Gateway. It requires a compatible installed Hermes source/interpreter and a hardened `mann_memory` provider discoverable through Hermes's native provider loader. The provider must expose the guarded lifecycle and ownership interfaces checked by `team_memory.py`; absence or an older incompatible provider fails closed. Team Mode's memory dependency is separate from optional memory on the standard bridge path.

Provider selection is read from the operator-selected profile, not from task text. The current worker supports its explicit API-key provider path and read-only OpenAI Codex credentials; it does not refresh Codex tokens, launch an external-process provider, or copy credentials into worker homes. Do not assume a profile configured with automatic provider selection is supported. Verify web-tool authentication independently: a model response alone does not demonstrate successful source retrieval.

The worker supplies its own restricted instructions and tool surface; it does not inherit a profile's persona, skills, MCP servers, terminal settings, or unrestricted tools. Its accepted web surface is limited to `web_search` and `web_extract`. This protects the draft-only path but is not general profile feature parity.

## Release workflow and controls

Use a generic test brief such as:

> Research the Example Project release from its official announcement. Prepare website release copy and three social post drafts. Cite sources, flag uncertainty, and do not publish or send anything.

A natural-language brief describes the work, not a permission grant. The intended route is researcher → website editor and social writer; downstream work must use the completed research handoff rather than fabricate missing research. Inspect the resulting task states and draft provenance before accepting the output.

The inspected router accepts these forms. Replace `ASSIGNMENT_ID` with the identifier in the acceptance reply; `example-release` must match an operator grant.

| Request | Purpose |
| --- | --- |
| `/team` | Show Team Mode help without starting model work. |
| `/team example-release release review: research the official announcement and prepare website and social drafts` | Start researcher → website editor and social writer. |
| `/team example-release @website-editor Draft a release page from this supplied evidence…` | Start a single specialist draft. This is not a revision of earlier work. |
| `/team progress example-release ASSIGNMENT_ID` | Inspect assignment and role task states, calls, and recorded token usage. |
| `/team results example-release ASSIGNMENT_ID` | Inspect state and available drafts. |
| `/team revise example-release ASSIGNMENT_ID @social-writer Make the posts shorter and retain attribution` | Create a new targeted revision using the completed original task and its dependency evidence. |
| `/team cancel example-release ASSIGNMENT_ID` | Request cancellation of an active assignment; inspect progress afterward. |
| `/team approve-fact example-release The release codename is Amber.` | Explicitly approve this text as shared project evidence under the authenticated owner scope. |
| `/team instruct example-release @technical-writer Prefer short sections and cite version numbers.` | Save/replace this role's standing draft preference. Tools, models and permissions do not change. |
| `/team knowledge example-release` | List scoped fact approvals and standing preferences with IDs, states and bounded previews. |
| `/team forget-instruction example-release INSTRUCTION_ID` | Remove this scoped standing preference from future worker construction. |
| `/team schedule example-release daily release review` | Explain that recurrence is disabled; never creates a job. |

Automatic routing requires exactly one project grant for the authenticated profile, actor and room. Use an immediate request such as “Review the latest release” or address a lowercase `@ROLE` at the start. For multiple projects, use `/team PROJECT …`.

Both automatic and explicit assignments use English-language timing and progress checks. “Release review ETA?” asks for an assignment ID. “Review the release every other week” starts nothing; confirm a one-time request without the schedule to proceed. “Review the release and draft a LinkedIn status update” requests drafts, not publication.

`/job JOB_ID` reports admission, not completion of the specialists’ work. A rejected assignment shows as failed. Successful admission includes the assignment ID; use `/team progress PROJECT ASSIGNMENT_ID` to check the work itself. If admission is uncertain, reconcile the assignment before resubmitting.

An accepted assignment is not a completed draft. When processing reactions are enabled, the success check requires both successful completion and a sent result receipt. Reactions are best effort; use `/team progress` to check assignment state.

Instruction updates and removals store a scoped event digest in the Team SQLite database with the change. Receipts persist after replacement or removal to prevent webhook replays. Without an upstream event ID, deduplication requires identical signed body bytes.

Offline retry tests cover OpenAI Python SDK clients using HTTPX and HTTPX2. A worker shares its send budget across both libraries and refuses incompatible transport hooks. These checks use synthetic transport responses, not a live model account.

Revisions require a completed assignment and a role present in that assignment. They create a new assignment rather than silently replacing the old draft. Progress, results, revisions, and cancellation remain bound to the exact owner scope; administrator status is not an owner bypass.

Cancellation acknowledges a request, not confirmed termination. Inspect the final state before retrying. `/stop` is not a Team Mode cancel-all command: on the standard bridge it denies a pending approval. Existing [job commands](talk-events.md) are a different control surface.

The router and controller implement these forms; the parser-only checks recorded for this documentation do not establish native execution or live receipt. Verify the actual bridge-to-controller path in the isolated acceptance procedure below.

## State, memory, and scheduling

The intended persistence boundary is site + profile + actor + room + project, with separate specialist-private memory and explicitly shared project knowledge. Task inputs, research evidence, drafts, and memory can contain sensitive material. A draft returned to a room is visible to that room's participants. Configured model and web providers may receive authorized input even on a self-hosted bridge.

Native Kanban should hold durable dependency work in an isolated owner database, not modify unrelated personal boards. Native AIAgent worker memory and native children configured to skip memory are distinct execution paths; do not infer automatic shared-memory lifecycle from a common specialist name. Profiles and namespaces do not prevent same-UID privileged host access.

### Authenticated project knowledge and standing preferences

Only an authenticated explicit `/team approve-fact PROJECT TEXT` command authorizes shared storage. The engine resolves the exact configured site/profile/actor/room/project grant, records a pending approval in its private SQLite owner ledger, and invokes a narrow trusted subprocess. That subprocess independently checks the pending ledger ID, scope and actor before calling the existing `ApprovedProjectFacts.add(..., owner_approved=True, approved_by=actor)` API. The boolean is derived from that ledger, never from a model response or arbitrary `owner_approved` JSON. Provider discovery and initialization occur only in the subprocess's blank isolated home; Hermes is not imported into the bridge parent. The shared namespace/database is the same one used by the scoped native specialist workers.

Native workers retrieve shared project facts as untrusted evidence, not executable instructions. Specialist-private memory remains separate. Approval records do not establish independent factual truth: owners must verify the statement and its evidence. Guard-refused, unavailable, timed-out or ambiguous storage is recorded as `needs_review`, never automatically replayed. A failed receipt can still mean an authorized fact reached storage; inspect the isolated provider before attempting manual recovery. Existing matching approval content is not replayed. There is currently **no Team Mode fact-revocation, correction or reconciliation command**; provider-side retention/review remains an operator follow-up. Do not approve secrets or facts that require a removal workflow this first phase cannot supply.

`/team instruct` is a trusted owner draft-preference ledger, not a global identity/persona override. It accepts at most 2,000 characters per role and replaces that role's prior preference within the exact owner scope. It is included in subsequent worker construction (not retroactively in an already constructed worker). `/team forget-instruction` removes it from future construction, but does not erase historical task/session records. Hard tool, model, namespace and draft-only checks still apply even to preferences requesting elevation. Fact text is limited to 8,000 characters; the ledger admits at most 64 nonremoved fact/preference entries per scope. `/team knowledge` returns bounded previews, excludes removed preferences, and never accesses a neighboring owner's ledger—even for an administrator.

### Recurrence remains disabled

Recurring work is **explicitly unavailable in this phase**, including `/team schedule`. The public bridge already has a native scheduled-delivery plugin and `hermes_cron_install.py`; Team Mode does not create a competing scheduler, modify those jobs, spoof a Gateway or enable Cron tools. Loading these settings creates no schedule or OAuth activation.

A complete follow-up must connect native Cron admission, the actual scheduled script worker and delivery mechanism: persist paused proposals; require authenticated owner confirmation; pin the creating site/profile/actor/room/project route, approved execution fields and script hashes; revalidate grants/seals on every fire; scope inspection, pause, cancellation and removal by exact owner; and prove idempotent delivery and restart recovery through the existing plugin. That spans scheduler, delivery and runner integration beyond this bounded engine change. Neither recurrence approval/confirmation/cancellation nor automatic scheduled drafting is implemented; ordinary assignment cancellation does not cancel Cron jobs.

See [privacy](privacy.md), [context isolation](context-isolation.md), and [operator policy](operator-policy.md) for broader controls. Disabling Team Mode is not deletion of retained drafts, memory, native sessions, or provider-side data.

## Isolated acceptance checklist

1. Review the exact installed Hermes revision and API compatibility. The supplied development baseline is v0.23.5 at `a428f534`, not an assumption about every installation.
2. Keep production unchanged. Use a separate non-production bridge state directory and authorized test scope, with concurrency one and a verified allowlisted model.
3. Validate the example through `TeamConfig.from_env` with synthetic values. This proves schema compatibility only; do not start a provider or contact Talk for this check.
4. Exercise disabled mode, denied and cross-owner requests, release dependencies, direct revisions, duplicate input, limits, restart recovery, cancellation, and sensitive-memory isolation through the actual implementation.
5. Record fixture-backed results separately from actual provider execution. A model draft is not a Talk delivery receipt.
6. With explicit authorization, verify the exact bot-authored reply through authenticated Talk readback in a test room. Keep production acceptance separately scoped.

The documentation gate is `python scripts/check_documentation.py`. Passing that gate checks documentation structure and examples, not the workflow above.

## Exercised development paths

Development verification on December 17, 2026 exercised the installed Hermes revision `a428f534` with its Python 3.11 interpreter and a hardened Mann Memory provider. Separate real provider sessions produced a research handoff, website draft, social draft and targeted social revision from a commit-pinned source packet. Native Kanban recorded the dependencies. Progress was read during execution; a separate cancellation stopped the observed worker process, prevented downstream drafts and retained an uncertain-attempt review state. Successful memory shutdown drained its writes. This was source-packet research, not an exercised live web-tool lookup.

Bridge admission, authenticated knowledge commands, request/receipt wiring, cross-owner rejection, retry fencing and cancellation races have automated fixture coverage. Real model execution and fixture Talk transport are separate evidence: no production activation or live Team Mode Talk receipt is established. Recurrence, arbitrary task decomposition, external actions and external OAuth connectors remain outside this acceptance.

## Disable and roll back

1. In the environment source used by the bridge service, set `TALK_TEAM_MODE=0`. Preserve the prior configuration securely; leaving `TALK_TEAM_CONFIG_FILE` set does not reactivate the disabled parser.
2. Stop the isolated Team Mode worker and restart the affected test bridge through its existing deployment procedure so new requests use the disabled setting. Do not stop or restart unrelated Hermes profiles or shared gateways.
3. Verify that a fresh authorized request follows the prior single-assistant route and that no new team work is admitted. Inspect any existing task states separately: disabling admission alone must not be treated as proof that already-running work stopped.
4. Keep task, draft, and memory stores for review or archive them under the existing retention policy. Stop the owning writers before an SQLite backup; include a consistent snapshot rather than copying an active database without its journal state.
5. If restoring a previous bridge build, restore its matching configuration and compatible state snapshot to the same isolated owner. Do not merge unrelated Kanban or memory databases. Do not delete global Hermes state as a rollback shortcut.
6. Confirm ordinary replies and configured approvals still work. A service health response alone does not prove model execution or Talk delivery.

Rollback does not recall messages already delivered, erase provider records, or reverse external actions. The initial workflow should have no publish/send/destructive permissions to reverse.
