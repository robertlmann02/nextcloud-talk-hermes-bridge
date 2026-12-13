# Native Nextcloud Talk: development feature status

Status: experimental, opt-in source implementation. Not a release, production migration, live-provider certification, or complete Telegram-parity claim. Legacy mode remains the default. The original source-inspection matrix in `telegram-parity-baseline.md` is a frozen baseline, not this implementation's acceptance certificate.

## Implemented and exercised in isolated tests

| Feature | Evidence and boundary |
|---|---|
| Native platform discovery and factory | The shipped installer, normal Hermes discovery namespace, and unmodified factory are exercised. Package-relative imports work with the loader-generated namespace. |
| Public gateway bootstrap and shutdown | Real `start_gateway()` reaches authenticated control-socket readiness, starts the native listener, and drains on planned shutdown. Source-path dependency availability in this test is not proof of production package admission. |
| Direct native text and replies | Signed loopback Talk webhooks traverse the existing durable bridge queue, real GatewayRunner, native authority, real agent, and signed outgoing HTTP. External model and Talk services are explicitly labeled protocol fixtures. No CLI execution path is selected. |
| Persistent conversation context | Consecutive turns persist distinct completed native admissions into the same session; the second model request contains the first exchange. |
| Native tools | A separate explicitly authorized terminal configuration executes a real harmless `printf` through the actual agent/tool runtime. Its persisted tool result is checked for exit code zero and exact stdout. The zero-tool configuration remains tested separately against caller-supplied grant claims. |
| Native command routing | A transport ceiling resolves definitions, aliases, availability and busy metadata from the installed Hermes registry; the real dispatcher and slash-authorization rules remain authoritative. Informational command dispatch and signed HTTP command/reply deduplication are tested. Admissibility alone does not certify every command's effects. |
| Model/status queries | Signed HTTP commands reach the native dispatcher without starting a model turn. The normal conversation and grants are preserved. Changing a model still requires upstream authorization and provider readiness. |
| Destructive-command confirmation preservation | A native reset request returns the upstream confirmation prompt instead of resetting silently. Plain `yes` remains an ordinary conversation turn and does not approve it. Interactive confirmation completion is NOT implemented. |
| Optional processing reactions | `TALK_NATIVE_REACTIONS=1` uses bot-signed reaction POST/DELETE requests and native processing hooks. Tracking is bounded and only the adapter's known reaction is removed. Off by default. Completion reactions describe processing lifecycle, not independent proof that a requested external action succeeded. |
| Threads, titles and silent sends | Outgoing metadata is validated, sealed in the delivery reservation and forwarded to the existing private signed client. Talk's reply/thread precedence remains unchanged. |
| Bot lifecycle and loop prevention | Authenticated join/leave notifications and bot-originated message notifications in authorized rooms are acknowledged without agent execution. Bad signatures and unauthorized rooms are still refused. |
| Conservative replay and recovery | Duplicate normalized events reuse durable receipts; changed content under the same identity conflicts. Missing/ambiguous execution or final delivery remains fenced. Null send receipts can be reconciled through bounded exact-reference readback, never a second POST. |
| Installation diagnostics | An explicitly selected gateway interpreter is checked outside cwd/PYTHONPATH for a distribution-owned native-capable package. The diagnostic does not install, enable, restart, import application code or open application databases. Installed-wheel and missing/incompatible-package scenarios are exercised. |

## Command policy

`native_commands.py` is an admission ceiling, not another Hermes command implementation. It preserves original command text and derives aliases and command definitions from the installed registry. Normal text has `allow_gateway_control=False`; accepted slash commands retain gateway authorization and the original authenticated actor, room and profile.

Protected approval/denial/clarification/cancellation controls, maintenance, privilege changes and unsupported background/plugin commands remain refused. They require an actor-, action- and run-bound control lane before they can safely bypass an executing turn. Arbitrary `yes`, numeric replies or model-generated authority claims must not activate that lane.

In particular, `/new` or `/reset` may display a required native confirmation prompt but cannot be reported as a completed reset without its authenticated confirmation callback. This implementation does not disable the confirmation setting or invent a `--yes` bypass. Some upstream help output may describe commands beyond this connector's current transport ceiling.

## Still unavailable or not accepted

- Live provider plus standard Nextcloud Talk-client end-to-end acceptance.
- Deployment into a PM-admitted, native-capable gateway environment. Copying plugin files does not provision its package dependency; a published older package with the same version label may lack required APIs.
- Interactive tool approvals, clarification answers, destructive-command confirmation completion, and safe priority interruption controls.
- Native media attachments, image/voice ingestion, speech replies, editing, incremental chat updates, scheduled/background resumption and complete guarded-memory lifecycle parity.
- Reactions verified against a live server/client rather than controlled HTTP protocol tests.
- Live voice, PWA/mobile acceptance, and microphone/audio transport. No deleted voice experiment is restored by these changes.

The inspected Talk bot API provides signed message and reaction endpoints, but no bot-authenticated editing or typing endpoint was established. The adapter therefore does not advertise message editing or async resumption, and it does not imitate the owner account to manufacture assistant typing/editing.

## Safety and deployment

Native mode is explicit operator opt-in; failures never downgrade into the legacy CLI path. The receiving adapter's native provenance and canonical profile identity are preserved. Caller-supplied internal flags, metadata, profile names or tool lists do not grant authority. One trusted profile binding is required; shared-profile use retains the existing explicit-trust policy.

No production core, installed plugin, profile configuration or service is changed by the tests. See `native-installation.md` before any authorized migration. Do not migrate a production bot until its actual client/provider path and required existing connector features pass, with an explicit migration and rollback approval.
