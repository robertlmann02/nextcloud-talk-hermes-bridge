# Upgrade, backup, and rollback

[Back to README](../README.md) · [Installation](installation.md) · [Privacy](privacy.md)

This administrator guide covers upgrading the default bridge from 1.0.13 to
1.1.0 while preserving configuration, history and external memory stores. An
upgrade does not opt into the experimental native gateway adapter; that separate
path requires the [native dependency and configuration gates](native-installation.md).

## Before changing an installation

1. Inventory the actual service executable, Python/SQLite versions, selected
   Hermes profile, plugin admission, configuration paths, AppAPI state, history,
   media caches, bridge queue/state and external memory DB paths. A repository
   checkout is not proof that it runs a live bridge.
2. Keep private, owner-only backups outside Git (directories 0700, files 0600).
   Record source revision, package versions, explicit environment settings and
   service definitions without printing credentials. Do not overwrite `.env`
   with `.env.example`: new-install YOLO/hook defaults are off, but explicit
   existing choices remain operator-owned. Compare missing keys deliberately.
3. For live SQLite databases use an approved runtime and SQLite's backup API
   with a consistent read transaction, not an ordinary copy of a WAL database.
   Restore a separate copy and verify integrity and logical table counts before
   accepting the backup. Include old JSON/JSONL history and AppAPI bot state.
4. Test the update in a new venv/private HOME with a fake Hermes executable.
   Install into a new directory rather than replacing a live source checkout.
   Review permission changes, request limits and pending work before switch-over.
5. Obtain deployment approval, quiesce affected workers/gateway, then switch the
   service to the updated installation. Never automatically repeat interrupted or ambiguous
   tool work or delivery; reconcile its receipts with the operator first.

## Bundled native cron plugin installer

```sh
nextcloud-talk-hermes-cron-install --hermes-repo /path/to/hermes-agent --dry-run
# Explicit file-write authorization, after stopping this gateway:
nextcloud-talk-hermes-cron-install --hermes-repo /path/to/hermes-agent --apply
```

No flags means audit only. The Python `install(path)` API remains an explicit
write operation for existing programmatic callers; use `dry_run=True` to audit.
The installer validates required resources and Python syntax without importing
plugin code, rejects symlinks/special files, retains operator-owned extra files,
stages owner-private bytes, verifies SHA256 content and serializes cooperating
installers with an advisory lock. A matching second apply makes no new backup.
It does **not** edit `.env`, config, Hermes core, plugin-enabled flags or services.

An existing target is renamed beneath
`plugins/platforms/.nextcloud_talk-backups/backup-*/nextcloud_talk` before the
staged tree is published. Each rename is atomic on the same filesystem; the
**pair is not an atomic exchange**. Keep the gateway stopped for the short gap.
Caught publication/readback failures restore the old tree automatically. A power
loss or SIGKILL can leave the target absent: inspect the printed backup and
recover while the gateway remains stopped. Backups are never pruned automatically.
An operator who can mutate these same-UID directories is inside the trust boundary;
the lock does not defend against hostile concurrent filesystem changes.

Audit then apply an exact printed backup:

```sh
nextcloud-talk-hermes-cron-install --hermes-repo /path/to/hermes-agent --rollback /path/to/hermes-agent/plugins/platforms/.nextcloud_talk-backups/backup-ID/nextcloud_talk
nextcloud-talk-hermes-cron-install --hermes-repo /path/to/hermes-agent --rollback /path/to/hermes-agent/plugins/platforms/.nextcloud_talk-backups/backup-ID/nextcloud_talk --apply
```

Rollback preserves the current target as another private backup, validates the
selected snapshot, and restores its exact file set (not a merge). Incomplete old
plugins fail validation and require manual operator recovery from the private
snapshot. The installer changes staged file modes to 0600/directories 0700; it
is not a general service/configuration/DB rollback tool.

## Newer Hermes explicit admission

Inspect the selected installation's `hermes --help` and `plugins --help` first.
Run `hermes --profile <name> plugins list` and explicitly authorize
`hermes --profile <name> plugins enable nextcloud_talk-platform` only if that
exact bundled manifest ID is listed. Older builds may discover platform files
without this command. Do not fake discovery or silently enable a different ID.
Fixed-environment launchers can refuse dependency-changing admission; use the
supported installer outside that launcher in the separately authorized target
scope, not manual edits to enabled flags or another profile. Read the current
[Hermes documentation](https://hermes-agent.nousresearch.com/docs).

Only restart the selected gateway after approval. Verify automatic due-time cron
execution, bridge delivery and actual destination-room receipt. Never infer this
from plugin listing, file installation, health or a manual `/deliver` call.

## State and external-memory boundary

Bridge-owned schema migrations operate on the bridge database only.
Existing Hermes and compatible local-memory databases,
OAuth caches, personas and native session stores are separate projects: this
installer does not migrate, reset, replace or repair them. Preserve configured
provider paths and namespace grants. Namespace prefixes on new message IDs do
not by themselves authorize deleting or rewriting older rows. History trimming is an explicit opt-in. The public runtime does not automatically
prune queue records; do not rely on validated retention settings as expiry guarantees.
See [privacy](privacy.md#retention-and-removal).

## Application rollback and acceptance

Retain the old venv/source and pre-upgrade snapshots. Stop the updated service with
approval, preserve its new state separately, point the service back to the old
runtime and restore a compatible DB snapshot only after checking whether newer
writes would be lost. Never attach an old executable to a newer schema blindly.
Validate unsigned-hook rejection, authenticated lifecycle, actor-bound approvals,
real signed Talk reply, memory/history isolation, long tasks, automatic scheduling
and configured media paths before calling the deployment successful.
