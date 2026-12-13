# Native Nextcloud Talk installation

## Two modes; no implicit migration

The platform plugin has two explicit operating modes:

- **Legacy (default):** the small cron delivery sender posts to an already-running
  bridge `/deliver` endpoint. `NEXTCLOUD_TALK_DELIVER_URL` and
  `NEXTCLOUD_TALK_DELIVER_SECRET` remain required by that mode. The source
  installer's existing audit/apply/rollback behavior is unchanged.
- **Native (opt in):** `platforms.nextcloud_talk.extra.mode: native` selects the
  in-process Hermes gateway adapter. It uses `extra.native`, an operator-owned
  map of uppercase configuration names to **strings**, and does not require or
  use the legacy delivery URL/bearer secret. Hermes owns agent execution.

Do not run both modes against the same bot callback or durable queue. Copying
plugin files does not switch modes, configure a bot, provision a bridge package,
change plugin enablement, or restart a service.

## The bridge package is a separate dependency

The native adapter imports `nextcloud_talk_hermes_bridge`. A copy of
`hermes_plugins/nextcloud_talk` alone cannot supply that package. A source checkout
on your shell's current directory or `PYTHONPATH` can hide this missing dependency
and is not an installed gateway dependency.

The manifest uses the installed Hermes extension's supported
`python_dependencies` list, with `nextcloud-talk-hermes-bridge==1.1.0`. This is a
shared declaration for the dual-mode plugin; Hermes does not support conditional
per-mode Python requirements there. The exact pin is deliberate: compatibility
with another release must be verified before widening it. **An older distribution
with the same 1.1.0 label may not contain the native implementation.** Version
metadata alone is insufficient. Do not assume an index release contains this
source tree, or treat successful file copying as a complete native installation.

The manifest leaves `requires_env` empty and lists legacy credentials under
`optional_env`, since a flat global list cannot express mode-conditional
requirements. The selected adapter validates its own required configuration.
These metadata fields do not supply secrets or replace the secure policy checks.

## Supported dependency provisioning

Use the owning Hermes checkout/profile and its ordinary PM-aware launcher. Review
its `hermes plugins --help` and `hermes pm --help` if your installed runtime
changes. On the inspected Python 3.14 runtime, plugin enable/install admission
resolves declared dependencies through Hermes PM, rather than mutating the
running interpreter with an ad-hoc package installer.

For a plugin already copied by the source installer:

```sh
# Select the intended owning profile with the normal Hermes launcher.
hermes plugins list --plain
# Replace this placeholder with the exact ID printed above, including any prefix.
hermes plugins enable <plugin-id>
```

Review the dependency-consent and authorization prompts. If Hermes specifically
requests dependency repair, use `hermes pm install`, then retry admission.
Dependency conflicts are not fixed by repeating repair: resolve the reported
constraint conflict first. For a reviewed, separately packaged native plugin
repository, `hermes plugins install <owner/repo> --ref <40-character-commit-sha>`
is the upstream install seam; **this bridge repository is not claimed to be such
a standalone root plugin repository or an already-published native release**.

If a launcher reports that `HERMES_INSTALL_STATE_DIR` fixes its environment, use
Hermes started outside that fixed-environment launcher in the owning install's
normal management context. An environment built under a fixed launcher would
never be selected by it. Do not bypass that admission refusal, hand-edit plugin
selection flags, unset launcher guards as a workaround, or silently install into
a shared Hermes environment. Confirm the service's actual selected interpreter
after provisioning; a bridge CLI running in a different venv proves nothing
about the gateway's dependency set.

If the pinned package cannot be resolved, or the available wheel lacks native
modules, **stop**. A reviewed native-capable distribution must first be made
available through the supported PM package source. The diagnostic below does
not publish one or turn source copying into dependency provisioning. Keep the
existing legacy deployment unchanged until the native dependency gate passes.

## Read-only installed dependency diagnostic

Pass the **exact Python executable used by the selected gateway**, retaining its
venv path rather than resolving the executable symlink to the base Python:

```sh
nextcloud-talk-hermes-cron-install \
  --check-native-dependencies \
  --gateway-python /absolute/path/to/gateway/venv/bin/python
```

The same diagnostic is available from the source checkout:

```sh
python -m nextcloud_talk_hermes_bridge.hermes_cron_install \
  --check-native-dependencies \
  --gateway-python /absolute/path/to/gateway/venv/bin/python
```

The output is JSON. Exit status `0` means the installed dependency resolves;
`1` means not ready or the interpreter probe failed; invalid CLI combinations
return `2`. The check cannot be combined with `--apply`, `--dry-run` or rollback.
No Hermes repository target is required for the diagnostic.

The probe:

- starts only the specified Python with `-I -B`, outside the checkout;
- strips inherited `PYTHONPATH`/`PYTHONHOME`, ignoring cwd and user-site packages;
- requires installed distribution metadata and the exact declared version;
- rejects editable distributions, resolution from the running source checkout,
  and module paths not owned by the installed distribution;
- passively resolves and parses the native configuration, transport, events,
  policy and execution API modules, checking the required definitions;
- reports a bounded-time failure and supported next steps without exposing the
  child's stderr or interpreting it as install instructions.

It never imports bridge/plugin application code, installs dependencies, loads
profile configuration, changes plugin flags, starts a gateway, opens a Talk
listener, touches bridge databases or restarts services. Python's existing
interpreter/site startup is still part of launching that interpreter; this is
not a sandbox for an untrusted Python environment. The result is a dependency
readiness gate, **not** proof of complete runtime compatibility, gateway
admission, a real provider response or delivery to a live Talk room.

## Native configuration boundary

Configure the operator-owned `platforms.nextcloud_talk.extra` with
`mode: native` and a `native` string map. The native configuration requires at
least `TALK_BOT_SECRET`, `NEXTCLOUD_URL`, `NEXTCLOUD_USER`,
`NEXTCLOUD_PASSWORD`, an absolute `TALK_BRIDGE_STATE_DIR`, `HERMES_PROFILE`,
`TALK_ALLOWED_ROOMS` and explicit actor policy (`TALK_AUTHORIZED_USERS` or
`TALK_ADMIN_USERS`). The gateway's separate `NEXTCLOUD_TALK_ALLOWED_USERS`
authorization remains required by its own policy. Do not expose secret values
in diagnostic output, shell argv, a public YAML example or inbound webhook JSON.

The default native listener is loopback `127.0.0.1:8783`, with ingress at `/hook`;
operator-managed TLS termination/proxy routing is separate. Native mode requires
secure policy and a single receiving profile. Do not weaken TLS, authorization,
profile isolation or approval settings to make a readiness check pass.

## Verification without touching a live install

`tests/test_native_install_dependencies.py` includes CLI isolation/error tests.
Opt in to its installed-wheel and actual Hermes manifest/PM-reader checks with
`TALK_NATIVE_INSTALL_ACCEPTANCE=1` using the prepared test interpreter and actual
Hermes dependencies. Supply `uv` on PATH; wheel building needs setuptools/wheel
available from the configured package source. Tests build a private source
snapshot, install the resulting real wheel into a scratch Python venv, run
outside the checkout without `PYTHONPATH`, and separately import its native
configuration/transport. Negative checks cover absent distributions, incompatible
versions, editable installs and missing native modules/APIs.

Use disposable scratch `HOME` and a distinct `HERMES_HOME` such as
`$HOME/test-profile` (not `$HOME/.hermes`), plus scratch `TMPDIR`,
`HERMES_INSTALL_STATE_DIR`, `HERMES_RUNTIME_DIR`, and
`HERMES_DISABLE_LAZY_INSTALLS=1`. No production plugin/core files or installed
Hermes dependency environments need to change. These tests do not exercise
real Talk credentials, paid providers or service restarts.
