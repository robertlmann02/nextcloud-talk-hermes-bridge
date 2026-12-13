# Operator policy and logging

[Back to README](../README.md) · [Configuration](configuration.md) · [Privacy](privacy.md)

Administrator policy reference for the default CLI-backed bridge. Use isolated
staging to verify admission, denial and the selected Hermes invocation together
before exposing a bot. The experimental native adapter also requires secure
policy, but has a separate configuration map and a single receiving profile;
see [native installation](native-installation.md).

## Admission and least privilege

Fresh installs use `HERMES_TOOLSETS=web,vision`, `HERMES_YOLO=0`,
`HERMES_ACCEPT_HOOKS=0`, and `TALK_POLICY_MODE=secure`. Secure mode requires the
exact stable actor ID in `TALK_AUTHORIZED_USERS` or `TALK_ADMIN_USERS`, and the
room token in `TALK_ALLOWED_ROOMS`. Empty lists deny; neither a display name nor
membership in a room grants bridge access. Use the stable actor ID produced by
the authenticated event adapter, not a guessed `users/` prefix.

Example with synthetic identifiers (replace these locally):

```sh
HERMES_PROFILE=default
HERMES_TOOLSETS=web,vision
TALK_AUTHORIZED_USERS=example-user
TALK_ALLOWED_ROOMS=example-room-token
TALK_POLICY_ROUTES='{"example-room-token":{"users":["example-user"],"tools":["web","vision"]}}'
TALK_POLICY_USERS='{"example-user":{"tools":["web"],"profile":"example-user-profile"}}'
```

`TALK_POLICY_ROUTES` is an operator-owned JSON object keyed by exact room token;
room records accept `users`, `tools`, `profile`, and `deny`. `TALK_POLICY_USERS`
is an operator-owned JSON object keyed by stable actor ID; user records accept
only `tools`, optional `profile`, and `deny`. These settings are not webhook
fields, slash-command grants or model instructions. User records do not replace
the global admission lists. Unknown fields and malformed policy are errors.

Effective tools are the intersection of the global list, the room's `tools`
when present, and the user's `tools` when present. An empty tools list grants no
tools; an omitted list adds no further restriction. An optional user `profile`
selects a private operator-provisioned profile, not a profile created automatically
by the bridge. If both room and user specify different profiles, the request is
denied rather than choosing one. The global profile remains the fallback.

`TALK_DENIED_USERS`, `TALK_DENIED_ROOMS`, and a room/user `deny: true` take
precedence even for administrators. A room `users` restriction also applies to
administrators. `TALK_USER_ISOLATION=1` includes the actor in the context isolation
key; it is not filesystem, process or credential isolation. Before native CLI
execution, secure mode refuses a profile shared by different authorized actors.
Assign distinct operator-provisioned profiles, or explicitly attest trusted native
sharing with `TALK_ALLOW_SHARED_NATIVE_PROFILE=1`. Explicit legacy mode retains
trusted sharing unless this setting is explicitly disabled. This exception shares
native flat memory/session state; it is not an isolation solution. Distinct profiles
are not automatically OS sandboxes. Use separate service identities and secrets
for mutually untrusted privileged workloads.

`TALK_POLICY_MODE=legacy` is an explicit migration exception that can retain
open-room/user admission when allowlists are absent; it never implicitly enables
YOLO or hook acceptance. Do not use it as an authorization-error workaround.
Preserve and review existing explicit deployment preferences rather than copying
a new example over the installation.

## Diagnostics versus persisted conversations

`TALK_LOG_CONVERSATIONS=0` is the new-install default. Setting it to `1` opts
into sensitive conversation diagnostics. Protect the bridge state directory using a limited service identity and
owner-private storage. Metadata logs default to the state's `logs/`
directory. An explicitly configured `TALK_BRIDGE_LOG` preserves that metadata
file location without changing its parent directory permissions; the file remains
mode 0600 and rotates. Opt-in content logs remain separately under
`private-content-logs/`. `TALK_BRIDGE_STATE_DIR` (or AppAPI's
`APP_PERSISTENT_STORAGE`) selects the default state location.
`TALK_LOG_MAX_BYTES=5242880` and `TALK_LOG_BACKUP_COUNT=3` configure
diagnostic rotation. Redaction is defense in depth, not a promise that
all arbitrary user-provided secrets will be recognized.

**Logging off does not mean no conversation persistence.** Bridge queue/results,
room context, configured local memory, media caches and native Hermes session or
provider logs have independent storage and retention. Rotation of one diagnostic
file does not delete them. Inventory each path before enabling logging or setting
retention; never publish these stores in reports, wheels, Docker contexts or Git.
Keep diagnostic exports outside the checkout and share only sanitized records.
See [privacy](privacy.md) for storage, retention, and removal limits.

## Public transport boundary

The package includes an opt-in SDK subprocess/callback transport module. It is not selected by the public CLI execution path. Native SDK callback
approvals, clarification, and streaming are therefore not enabled public
features. Public approvals use the CLI broker; job cancellation requests have
the settlement limits described in [events and controls](talk-events.md).
