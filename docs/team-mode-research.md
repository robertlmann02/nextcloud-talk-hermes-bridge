# Team Mode: product research and design boundaries

Research reviewed December 17, 2026. This is a source-based comparison, not a Marblism integration announcement or a claim of feature parity. Nextcloud Talk Hermes Bridge is an independent MannIndustries project. See [Team Mode](team-mode.md) for the experimental bridge implementation and its acceptance requirements.

## What Marblism documents

### Collaboration in one conversation

Marblism announced Rooms on November 4, 2026: several AI employees and human teammates share one project conversation, requests route by role, and users can target an employee with an `@` mention. Employees can hand work to each other, a Work tab collects outputs, and one control stops everyone.[1]

This is useful interaction research for a release workflow: research first, then hand the evidence to a website editor and social writer. It does not establish a compatible protocol, bridge behavior, or permission to reproduce another product's interface.

### Specialist roles

The official getting-started guide lists seven employees: Eva (executive assistant), Sonny (social media), Penny (blog writing), Stan (sales), Rachel (reception), Linda (legal documents), and Walter (website building). Walter is described as an hours-plan feature.[2]

These are Marblism's public product names, not the bridge's specialist identities. The bridge's proposed eleven-role roster adds software engineering, code review, research, documentation, and system administration while organizing overlapping business roles separately. Role labels do not establish connected inboxes, publishing, calling, or legal-review capability.

### Knowledge and instructions

Marblism describes four distinct layers: chat-derived memories belonging to an individual employee; task context supplied when work executes; a shared Brain containing durable knowledge; and employee Guidelines defining behavior.[3] Brain entries can be assigned to selected employees rather than universally shared.[4]

The relevant design lesson is to distinguish private specialist memory, explicitly shared project knowledge, task-local evidence, and operator instructions. Sharing a room must not implicitly grant access to every participant's private memory. Namespaces are logical access controls, not OS sandboxes.

### Tasks, scheduling, and permissions

Marblism documents one-time, recurring, and connected-app-event tasks, with an assignee, description, timing, and goal. Not all employees support app events.[5] Its integration guide distinguishes reading from mutations, and exposes Always allow, Ask every time, Auto, and Never allow policies. Unattended automations that mutate an app require Always allow. The guide documents limits of 200 automation runs per workspace per day and 15 events per automation per ten minutes; excess events are skipped.[6]

These are product-specific policies and limits, not bridge defaults. Team Mode should use explicit operator grants and bounded execution, keep external mutations disabled in its initial draft-only path, and avoid treating a task description or model decision as approval. A durable queue is not a scheduler: scheduling must remain disabled until its actual execution and delivery path is wired and exercised.

## Public API and OAuth uncertainty

Marblism's API article, dated May 1, 2026, says it does not offer a public API and does not currently place one on its roadmap.[7] This is the documented position in the sources reviewed, not proof that no private or newly introduced endpoint exists.

The candidate endpoint `https://ai.marblism.com/mcp` has **no verified OAuth contract in this review**. Do not infer supported scopes, authorization or token endpoints, discovery metadata, dynamic registration, refresh behavior, tool names, or subscription entitlement from its name. No authenticated MCP/OAuth exchange was performed for these docs.

Any future connector must be independently configurable and disabled by default. Native Team Mode must not require a Marblism account, subscription, credentials, or activation. An OAuth placeholder is not an operational connector. Before activation, require official documentation, explicit operator consent, verified discovery and registration behavior, bounded tool grants, secret handling, revocation, and a real isolated protocol test.

## Applying the research to Hermes

The current official Hermes documentation is the authority for upstream capabilities; the historical documentation address redirects to the current site.[8] Current documentation does not establish the API contract of an older installed runtime. The implementation compatibility target supplied for this work is Hermes v0.23.5, revision `a428f534`; runtime-specific adapters must be checked against that source rather than guessed from today's website.

The implementation direction is to reuse native Hermes facilities where actually connected:

- **Kanban:** durable dependency tasks in an isolated owner-scoped database, not the operator's unrelated board.
- **AIAgent:** bounded native execution for specialist workers; persistent specialist memory must be separated from native children configured to skip memory.
- **Cron:** only a verified scheduling adapter may activate recurring work. A config field, task row, or scheduler design alone is insufficient.
- **Memory:** separate task handoffs, specialist-private records, and explicitly shared project knowledge. Retrieval and automatic memory writes need their own acceptance evidence.

These are design and review criteria, not a blanket claim of installed-runtime or production acceptance. Consult [the operating guide](team-mode.md) and the implementation's tests for the connected paths.

## Comparison at a glance

| Area | Marblism's documented experience | Bridge scope and evidence requirement |
| --- | --- | --- |
| Collaboration | Rooms, role routing, mentions, handoffs, shared outputs.[1] | Experimental Talk routing; prove actual command parsing and dependency handoff. |
| Roles | Seven named business employees.[2] | Configurable eleven-role roster; role presence is not integration acceptance. |
| Knowledge | Individual memories, task context, Brain, Guidelines.[3] [4] | Explicit private/shared boundaries; exercise worker memory lifecycle separately. |
| External actions | Connected apps and configurable mutation policies.[6] | Draft-only initial workflow; no automatic publish, send, call, or system mutation. |
| Scheduling | One-time, recurring, app-event tasks.[5] [6] | Disabled unless a real scheduler-to-worker path is connected and tested. |
| Integration API | No public API documented in the reviewed article.[7] | No subscription dependency; candidate MCP/OAuth contract remains unverified. |

## Verification boundaries

Official documentation establishes what the vendor describes, not independent performance, security, availability, or account acceptance. This review did not access a Marblism account, authenticate the candidate MCP endpoint, change a subscription, or perform live Talk delivery. Keep protocol fixtures, actual provider calls, and authenticated Talk readback as separate evidence categories.

## Sources

[1] https://news.marblism.com/162454-introducing-rooms-your-team-ai-employees-in-one-conversation
[2] https://help.marblism.com/en/articles/17217749-getting-started-with-marblism
[3] https://help.marblism.com/en/articles/15688039-how-to-make-your-agents-remember-something
[4] https://help.marblism.com/en/articles/14182121-using-the-brain
[5] https://help.marblism.com/en/articles/15687910-how-to-create-a-task-for-your-ai-employees-and-get-better-results-every-time
[6] https://help.marblism.com/en/articles/15278633-what-integrations-are-available
[7] https://help.marblism.com/en/articles/14826186-when-will-the-api-be-available
[8] https://hermesagent.com/docs
