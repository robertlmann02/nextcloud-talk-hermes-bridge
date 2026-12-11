# Installation methods and compatibility gates

## Source / Python package

Python 3.11+ is required. Use a dedicated virtual environment (`python3 -m venv
.venv`, activate it, then `python -m pip install .` or `-e .` for development).
A wheel install includes the sibling `hermes_plugins.nextcloud_talk` package and
its manifest plus bridge migration resources; the cron installer needs neither
an editable checkout nor a separate download. The bridge runtime itself uses
standard-library Python; Hermes and optional media tools are separate dependencies.
Do not replace existing configuration with examples. Protect secrets using
`umask 077`; use the README's non-overwriting example-copy command only for a new
installation. Set `HERMES_BIN` to the intended compatible executable and verify
its actual profile and transport before exposing the bridge.

## systemd

The user-unit template assumes `~/nextcloud-talk-hermes-bridge/.venv` and a
protected `.env` in that checkout. Review paths before installation. It uses
owner-private file creation, no-new-privileges, control-group stop and restart on
failure. `NoNewPrivileges` can intentionally block sudo-based media helpers;
prefer a least-privilege mounted source or review a narrowly scoped override.
It does not sandbox every Hermes tool. Service installation/reload/restart needs
separate operator authorization, particularly for an existing deployment.

## Docker / AppAPI

The Dockerfile includes both bridge and sibling delivery plugin and runs as UID
10001 by default. Persist `/nc_app_hermes_talk_bridge_data` and `/app/hermes-home`
with ownership suitable for that UID; root-owned bind mounts need operator setup.
Keep the published host port on loopback and use a TLS reverse proxy. Override
`TALK_BRIDGE_BIND=0.0.0.0` inside the container if loading a source example env.

The default image is **bridge-only**: it does not claim that a floating PyPI
`hermes-agent` or an unverified upstream HEAD supplies a working model backend.
Provision an approved compatible runtime in the container (including all its
native dependencies), or build with `--build-arg HERMES_REQUIREMENT='<immutable
operator-reviewed requirement>'`. `HERMES_BIN` must resolve inside the container;
a host executable path is not sufficient. Never embed provider credentials in
build arguments or images. A bridge-only image can answer health but cannot run
model tasks until this gate is satisfied. No working Hermes version pin is asserted
for this candidate. Do not publish this image as a ready AppAPI model backend.

Build verification is separate from real model/Nextcloud acceptance. Container CI
is build-only for linux/amd64 and linux/arm64; it never auto-publishes. Source and
wheel compatibility rely on Python/stdlib APIs, not bundled architecture-specific
executables. Actual ARM64 and x86-64 container runs with a Hermes backend, media
binaries and AppAPI remain release acceptance checks unless explicitly reported.

## Troubleshooting

- Installer audit makes no changes: use `--apply` only after reviewing its target.
- Missing plugin resources: inspect wheel contents; do not copy an arbitrary plugin
  from a different Hermes revision or enable a guessed ID.
- Plugin listed but no cron receipt: check explicit profile admission, gateway env,
  automatic due-time execution, delivery secret and exact room independently.
- Healthy bridge but failed tasks: inspect the actual `HERMES_BIN`, runtime and
  profile. Health is not proof of model credentials, memory or tool permissions.
- AppAPI mutation rejected: verify intended AppAPI deployment credentials and
  forwarded authentication headers; never disable authentication to test routing.
- Interrupted upgrade: keep the gateway stopped and use the printed private backup;
  see [upgrade](upgrade.md). No live config/DB repair is performed by the installer.
