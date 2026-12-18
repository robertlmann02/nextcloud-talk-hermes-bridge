# Team Mode design notes

Team Mode is an optional feature of Nextcloud Talk Hermes Bridge, developed by MannIndustries. It coordinates specialist drafts within an authorized project scope. See the [operating guide](team-mode.md) for configuration, explicit activation, commands, acceptance checks and rollback.

## Collaboration model

The initial multi-specialist workflow routes a release brief to a researcher, then hands the completed evidence to a website editor and social writer. Direct specialist assignments and targeted revisions are also supported. This is not arbitrary task decomposition or a connected publishing workspace.

The configurable roster covers eleven responsibility areas. A specialist's name or role does not grant access to external accounts, shell execution, email, calendar changes, calling, publishing or legal authority. Initial execution is draft-only.

## Knowledge and authorization

Keep four boundaries distinct:

- Task-local inputs, evidence and handoffs.
- Specialist-private memory.
- Explicitly approved shared project facts.
- Operator configuration and authenticated standing draft preferences.

Sharing a room does not grant access to another owner's private memory. Authorization is scoped to site, profile, actor, room and project. Profiles and namespaces are logical boundaries, not operating-system sandboxes. Shared facts are untrusted evidence, not executable instructions or independently verified truth.

## Native runtime components

- Native Hermes agent workers provide bounded specialist execution through the configured compatible runtime.
- Native Kanban records dependency work in an isolated owner-scoped database, separate from unrelated boards.
- The compatible Mann Memory provider maintains guarded specialist-private and approved shared knowledge.
- The existing scheduler remains separate. Team Mode recurrence is not implemented; a durable task queue alone is not a scheduler.

The implementation's exercised development baseline is recorded in the [operating guide](team-mode.md#exercised-development-paths). Compatibility with a different installed runtime requires separate verification.

## Optional activation

The standard single-assistant route remains the default with `TALK_TEAM_MODE=0`. Operators can opt in with `TALK_TEAM_MODE=1` and a valid private configuration after checking runtime dependencies, model access and exact authenticated grants. The [activation procedure](team-mode.md#enable-team-mode-explicitly) starts with an isolated test deployment rather than modifying production.

Team Mode has no additional collaboration-service account or subscription requirement. External OAuth/MCP connectors are not implemented. Future connectors require separate operator consent, verified protocol contracts, narrow grants, credential protection, revocation and isolated acceptance before activation.

## Verification boundaries

Keep automated fixture coverage, actual provider execution and authenticated Talk delivery readback as separate evidence. Configuration validation does not prove successful model execution; a model draft does not prove a Talk receipt. Source publication does not activate Team Mode, deploy production changes or authorize paid integrations.

Recurring work, arbitrary task decomposition and external actions remain outside the initial implementation. See the [acceptance checklist](team-mode.md#isolated-acceptance-checklist) and [rollback procedure](team-mode.md#disable-and-roll-back) before operational use.
