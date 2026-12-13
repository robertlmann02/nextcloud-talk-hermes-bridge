# Native Nextcloud Talk: development feature status

MannIndustries maintains this independent integration. **Native mode is experimental and opt-in; legacy mode remains the default.** This is a source and isolated-test audit of bridge revision `3a15a05`, reviewed December 13, 2026, against the available Hermes source at `a428f5344f777ccafe389c79d5b09384abef1437`. It is not a release, production migration, live-provider certification, or complete Telegram-parity claim.

The original source matrix in [the Telegram parity baseline](telegram-parity-baseline.md) remains historical. Its current-source delta section records improvements without treating old missing-feature findings as current defects.

## Product capability classifications

The status applies to the specified execution path, not every deployment. **Available** means exercised behavior within the stated evidence boundary, **optional** requires configuration or dependencies, **experimental** means opt-in with incomplete acceptance, **planned** identifies future work, and **unsupported** means absent or refused on that path. No status here implies live-provider or standard-client certification.

| Capability | Classification | Verified scope |
| --- | --- | --- |
| Standard conversations and context | Available | Scoped context and CLI contracts exercised with controlled backends. |
| Native Hermes Gateway and platform adapter | Experimental | Real runner, authority, agent, session persistence, tools and signed replies exercised against loopback model/Talk fixtures. |
| Telegram functional parity | Experimental / incomplete | Selected functionality compared; complete parity unsupported. |
| Native commands, session management, model/profile selection | Experimental | Routing and informational queries tested; switching, resume and destructive confirmation completion not fully accepted. Standard profile/model selection is administrator configuration. |
| Voice messages and speech recognition | Optional | Standard audio-resolution/transcription contracts tested; actual speech-provider processing not exercised in this audit. Native unsupported. |
| Spoken responses | Unsupported | No accepted connector TTS workflow. |
| Continuous live voice | Planned | Development direction only; no demonstrated complete connector experience. |
| Streaming Talk responses and typing | Unsupported | Native editing/drafts refused; typing is a no-op. |
| Progress indicators | Optional | Standard notices/heartbeats and optional status reactions; native reaction contracts tested. |
| Interactive approvals | Available / experimental by path | Standard requester-bound contracts tested; optional SDK callbacks separate; native unsupported. |
| Clarification workflows | Experimental | SDK callback contracts exist; standard/native complete interaction unaccepted. |
| Media and attachments | Optional | Standard configured image/audio/PDF processing; native unsupported. |
| Generated artifact delivery | Experimental | Custom runtime/DAV components tested with controlled clients; not automatic standard/native publication. |
| Scheduled automation | Optional | Authenticated delivery and cron-plugin contracts tested; actual automatic due-time delivery still requires acceptance. |
| Background tasks | Available / unsupported by path | Standard queued processing and notices tested; detached native completion/resumption unsupported. |
| Mann Memory integration | Optional | Standard compatible SQLite retrieval tested; native provider lifecycle unaccepted. |
| Cross-platform memory | Experimental | Requires authorized identity linking and provider configuration; not demonstrated end to end here. |
| Advanced memory reasoning | Unsupported as a bridge-owned engine | Compatible evidence-linked records can be read; reasoning/extraction belongs to the separately verified provider. |
| User and assistant representations | Optional | Compatible stored cards can be retrieved; generation/review/consolidation are provider responsibilities. |
| Security and authorization | Available | Signature, admission, grants, actor binding, deduplication and uncertain-delivery contracts exercised; not an OS sandbox or independent security certification. |

### Evidence categories

- **Isolated integration tested:** real bridge/gateway components execute in disposable state. External model and Talk HTTP endpoints are protocol fixtures, not live services.
- **Contract/unit tested:** controlled handlers, clients, subprocesses or stored fixture records verify a bounded contract. This does not certify the complete user workflow.
- **Source present / acceptance pending:** an implementation or routing hook exists, but its full effects are not established by these tests.
- **Unsupported in native mode:** explicitly refused, a no-op, or no native transport implementation is present. Legacy features and optional SDK primitives do not fill this gap automatically.
- **Live accepted:** would require the configured provider, actual Nextcloud server, intended Talk clients and remote receipts. No capability below is assigned this classification by this audit.

## Implemented and exercised in isolated tests

| Feature | Evidence and boundary |
|---|---|
| Native discovery, factory, startup and shutdown | `adapter.py`, `native_adapter.py`; `test_native_plugin_loading.py` exercises the shipped installer in a disposable layout, normal discovery namespace and unmodified factory. Real `start_gateway()` reaches authenticated control-socket readiness, starts the listener and drains on planned shutdown. This source-path test is not production package admission or a Talk/provider health check. |
| Direct native text and replies | `native_transport.extract_text`, `NextcloudTalkAdapter.build_native_event`; `test_native_gateway_acceptance.py` sends signed loopback webhooks through the durable bridge queue, real GatewayRunner, native authority and AIAgent, then checks signed outgoing HTTP and positive remote IDs from the Talk fixture. No Hermes CLI execution path is selected. |
| Persistent conversation context | The gateway acceptance test persists distinct completed native admissions into one session and checks that the later model request contains the earlier exchange. This proves tested consecutive-turn continuity, not all session-selection, restart or cross-platform scenarios. |
| Native tools and grants | Separate zero-tool and explicitly authorized terminal scenarios exercise the real agent/tool runtime. A harmless `printf` result is persisted with exit code zero and exact stdout. Caller-supplied tool/trust claims do not grant authority. This does not certify every tool, skill, MCP server or provider. |
| Native command routing | `native_commands.py` obtains definitions, aliases, gateway availability and busy metadata from the installed Hermes registry; the real dispatcher and slash-authorization rules remain authoritative. `test_native_commands.py` and gateway acceptance cover informational dispatch, access denial and signed HTTP deduplication. Transport admissibility is not proof of every command's effects. |
| Model/status queries | Signed `/model` and `/status` requests reach the native dispatcher without starting a model turn or replacing the conversation/grants. Model/provider changes and profile/session mutations remain separately gated and are not accepted by a query test. |
| Destructive-command confirmation preservation | A native `/new` request returns the upstream confirmation prompt instead of resetting silently. Plain `yes` remains an ordinary conversation turn with the existing history. Interactive confirmation completion is unsupported; displaying the prompt is not a completed reset. |
| Optional native processing reactions | `TALK_NATIVE_REACTIONS=1` enables bot-signed reaction POST/DELETE requests and native processing hooks. `test_native_enhancements.py` checks HMAC, bounded tracking and removal of only the adapter's known reaction; actual base hooks are exercised against a loopback HTTP fixture. Off by default. Reactions report processing lifecycle, not independently verified external task success. |
| Threads, titles and silent sends | Outgoing metadata is validated, sealed in the delivery reservation and forwarded to the private signed client. Reply parent is preserved separately from thread identity. `test_native_enhancements.py` uses a recording client for forwarding; this is not live thread/client acceptance or Telegram forum-topic equivalence. |
| Bot lifecycle and loop prevention | Signed join/leave and bot-originated message notifications in authorized rooms are acknowledged without agent work. Invalid signatures and unauthorized rooms are refused (`test_native_enhancements.py`). This is not a general native participant/reaction/edit-event hook implementation. |
| Conservative replay and recovery | `test_native_transport.py` covers durable deduplication, changed-content identity conflicts, interrupted-work review fencing, and positive receipts. Null/uncertain POST receipts can use bounded exact-reference readback, never a second POST. `test_native_adapter.py` exercises real base lifecycle contracts with controlled message handlers/client doubles; these are not all full-runner scenarios. Unknown execution/delivery remains fenced, not automatically retried. |
| Passive installation diagnostics | `hermes_cron_install.py` checks an explicitly selected interpreter outside cwd/PYTHONPATH for a distribution-owned, native-capable package, without enabling plugins or opening application databases. Unit diagnostics passed in this audit. The opt-in installed-wheel/real-PM tests exist but were skipped in this run; copying plugin files alone does not provision the dependency. |

## Commands, sessions, models and profiles

`native_commands.py` is an admission ceiling, not another Hermes command implementation. Normal text has `allow_gateway_control=False`; admitted slash commands preserve original text, authenticated actor, room, native provenance and canonical profile. The upstream dispatcher still applies permissions, availability and busy policy.

The current ceiling names `help`, `commands`, `whoami`, `status`, `profile`, `usage`, `context`, `new`, `model`, `resume`, `sessions`, `title`, `compress`, `reasoning`, `personality`, `fast`, `insights` and `agents`, with applicable installed aliases. This is a source inventory, not a guarantee every command is available or that its effects have been exercised. Registry failures, unknown commands and unsupported plugin/background commands fail closed rather than becoming model prompts. Upstream help can list more than this connector admits.

Protected approval/denial/clarification/cancellation controls, maintenance and privilege changes remain refused. They need an actor-, action- and run-bound control lane before safely bypassing an executing turn. Arbitrary `yes`, numeric replies and model-generated authority claims cannot activate it. `/new` or `/reset` must not be described as a completed reset without the upstream authenticated confirmation callback; there is no connector-created `--yes` bypass.

Profile query dispatch and canonical launch-home/profile-conflict checks are covered. Multi-profile switching, session resume/rotation, compression, model changes, reasoning-setting changes and every busy/steering scenario are **not** comprehensively accepted. Admitting `/resume` does not override `interactive_resume=False`, and admitting `/agents` does not establish background completion wake-up.

## Capabilities that must not be conflated

| Area | Current classification and boundary | Source / isolated evidence |
|---|---|---|
| Images, documents and inbound voice/STT | **Legacy conditional; native unsupported.** The legacy extractor can resolve images, extract bounded PDF text and transcribe accessible audio with configured dependencies. Native extraction disables enrichment and rejects recognized file-share media. A mocked transcript is not an executed speech-recognition test. | `bridge.extract`, `talk_media_resolve.py`, `talk_document_resolve.py`, `talk_voice_transcribe.py`; `test_bridge_extract.py`, `test_voice_transcribe.py`, `test_media_backends_security.py` |
| Outbound media and artifacts | **Optional bridge primitives; native unsupported.** DAV/share artifact publication and scoped runtime delivery exist, with controlled-client tests. They are not enabled automatic publication in the standard CLI path, nor native attachment/image/album/audio/video sends. | `artifacts.py`, `runtime.py`; `test_artifacts_v2.py`, `test_runtime_artifacts_v2.py`; native adapter explicitly rejects media methods/files |
| Whole-file TTS and `/voice` modes | **Native unsupported; no accepted connector TTS workflow.** Legacy `/voice` is explanatory help, not a persistent speech-mode switch. A generic file artifact is not a native voice reply. | `bridge.handle_slash_command`, `NextcloudTalkAdapter.send_voice` / `send_audio` |
| Live voice, streaming PCM, microphone and calls | **Not implemented by this native adapter.** Voice notes/STT do not provide duplex audio, WebRTC/call participation, barge-in, or a voice frontend. The historical Telegram comparator does not establish streaming PCM either. | Native text-only event/send surface; historical parity baseline |
| Chat streaming, drafts, edits, deletes and typing | **Native unsupported/no-op.** `SUPPORTS_MESSAGE_EDITING=False`; edit/draft/delete methods refuse and `send_typing` does nothing. Model-provider streaming inside the engine is not incremental Talk output. No bot-authenticated editing/typing implementation was established in the inspected source; this is not a claim that every Talk API/version lacks one. | `native_adapter.py`; `test_native_adapter.py` and source inspection |
| Progress and reasoning | **Processing reactions implemented; richer presentation unaccepted.** Legacy long-task notices/heartbeats are not typing. Native status reactions are not token streaming, tool-progress detail, or a dedicated reasoning display. `/reasoning` admission alone proves neither a setting change nor presentation parity. | Native processing hooks; `runtime.py`, `bridge.py`, `native_commands.py` |
| Approvals, clarifications and inline controls | **Legacy/SDK contracts exist; native interaction unsupported.** Legacy actor/run/card-bound controls and optional SDK callback machinery must be distinguished from native `send_exec_approval`, `send_clarify` and inline confirmation, which refuse. Native plain replies cannot approve, answer a pending clarification or complete a destructive confirmation. | `approvals.py`, `callbacks.py`, `sdk_client.py`; `test_approvals_v2.py`, `test_callback_broker_v2.py`, `test_sdk_callbacks_v2.py`; native refusals |
| Cron and proactive/cross-platform text | **Separate delivery paths; end-to-end acceptance pending.** Registered standalone sender uses the legacy bearer-authenticated `/deliver` endpoint; native listener exposes `/hook`, not `/deliver`. Native `send` can deliver allowed-room text when connected, but scheduled automatic firing, cross-platform route ownership, receipts and follow-up continuity need separate tests. `get_chat_info` is synthetic, not discovery. | `adapter._standalone_send`, `register`, `NativeTransport`, `NextcloudTalkAdapter.send`; `test_hermes_cron_plugin.py`, `test_exapp_endpoints.py` |
| Background work, interruption and resumption | **Native unsupported/unaccepted.** `supports_async_delivery=False`, `interactive_resume=False`; no detached completion wake lane. Durable workers are not async resume/steering parity. Queue cancellation fencing is tested, not safe user-facing interruption/settlement. | Native adapter flags; `native_commands.py`; `test_native_adapter.py`, `test_job_queue_v2.py` |
| Mann Memory / compatible local SQLite context | **Legacy integration differs from native lifecycle.** `talk_context.py` indexes messages and reads compatible durable memories, conclusions and representation cards. Native transport does not run the legacy context-packet/enrichment path. Native gateway tests disable memory/user-profile loading; they do not certify Mann Memory plugin integration, review/writeback or cross-platform recall. Optional SDK tests are a separate stateless path, not native gateway memory acceptance. | `talk_context.py`, `bridge.handle`, `sdk_entry.py`; `test_context_v2.py`, `test_context_fresh_topics.py`, gateway fixture configuration |
| Representations and memory isolation | **Local retrieval contract tested, not an independent reasoning engine.** Fixture SQLite tests preserve namespace boundaries and room-scoped raw-message retrieval; workspace scope deliberately broadens retrieval. Durable memories/global conclusions and representation cards can remain namespace-wide. Cards are read from compatible storage; these tests do not establish generation, review, deletion, identity unification or live cross-platform parity. | `talk_context.build_local_memory_context`; `test_context_fresh_topics.py`, `test_talk_context_packet.py`, `test_context_v2.py` |
| Rich text and long output | **Text transport present; full presentation parity pending.** No Talk-specific rich/code/table negotiation is implemented. Native sends enforce a 28,000-character bound; complete ordered chunking, overflow artifacts and partial-send recovery are not certified by the short-response acceptance tests. | `NativeTransport.send_text`, `NextcloudTalkAdapter.MAX_MESSAGE_LENGTH`; legacy standalone path has a separate 30,000-character truncation limit |
| Client controls and mobile/PWA behavior | **Acceptance pending; custom controls need a supported frontend surface.** Plugin registration does not install Talk web/desktop/mobile UI, inline buttons or microphone capture. Plain signed text works in fixtures only, not a client compatibility matrix. | Historical baseline; no live-client tests in this audit |

## Security and deployment boundary

Native mode never downgrades into legacy CLI execution on failure. HMAC authenticates the transport, not every actor or tool: explicit bridge room/user policy, intersected tool grants and the gateway allowlist still apply. The adapter keeps receiving-adapter provenance, empty public metadata and canonical profile identity; untrusted internal flags/profile/tool claims do not grant authority. A trusted profile binding is required, and shared-profile use retains explicit-trust policy (`permissions.py`, `test_permissions_v2.py`, `test_native_registration.py`, `test_native_gateway_acceptance.py`).

These controls are not an OS sandbox, complete secret/privacy audit or provider confidentiality guarantee. Native sources use room/actor identifiers under the configured adapter/profile; globally collision-free multi-server identity and cross-platform identity unification are not certified. Room-scoped raw-memory retrieval does not make all namespace-level records private to that room. Logs, external tools, stored context and provider transmission require operator review.

Live provider plus standard Talk-client acceptance, actual production package-manager admission, required legacy feature preservation, and explicit migration/rollback approval remain prerequisites to migration. Tests did not change production services, installed plugins, profile configuration or application state. See [native installation](native-installation.md).

## Audit verification

On December 13, 2026, the complete repository test suite was run in an isolated Python 3.14.9 environment with disposable HOME, HERMES_HOME, install/runtime roots and temporary state, no inherited provider credentials, and test-only source/dependency paths for the inspected Hermes revision. `TALK_NATIVE_GATEWAY_ACCEPTANCE=1` enabled real loader/bootstrap and runner scenarios against loopback fixtures. The command shape was:

```sh
TALK_NATIVE_GATEWAY_ACCEPTANCE=1 python -m pytest tests -q -rs \
  -p no:cacheprovider --basetemp="$AUDIT_SCRATCH/pytest" \
  --junitxml="$AUDIT_SCRATCH/tests.xml"
```

Result: **653 passed, 10 skipped, 169 subtests passed**; exit status 0. Nine skipped cases require the separate `TALK_NATIVE_INSTALL_ACCEPTANCE=1` wheel/real-PM opt-in; one requires the separate optional SDK native-runtime selection. The run emitted a pytest-asyncio default-loop-scope deprecation warning. There were no live provider, live Nextcloud, due-time cron, real STT/TTS or Talk-client acceptance tests. Source availability via test PYTHONPATH is not proof that a production interpreter owns an installed native-capable distribution.
