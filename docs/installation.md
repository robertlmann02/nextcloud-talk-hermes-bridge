# Installation and deployment

[Back to README](../README.md) · [Configuration](configuration.md) · [Troubleshooting](troubleshooting.md)

## Prepare the environment

For administrators deploying the default CLI-backed bridge. The experimental
gateway-native adapter is a separate opt-in path; use [native installation](native-installation.md)
and review its feature limits before planning a migration.

Use a dedicated Linux/POSIX service account and Python 3.11+. Install and configure Hermes separately, including its chosen model, accounts, profile, and tools. Confirm the executable supports the bridge's query-file/one-shot/quiet CLI invocation; a `hermes` executable on PATH alone does not establish compatibility.

Before exposing a bot, prepare exact user and room grants, separate secrets, a TLS reverse proxy, and private persistent storage. Review [operator policy](operator-policy.md) and [privacy](privacy.md). Existing deployments should follow [upgrade and rollback](upgrade.md), not copy a new environment over current settings.

## Source / Python package

```bash
git clone https://github.com/robertlmann02/nextcloud-talk-hermes-bridge.git
cd nextcloud-talk-hermes-bridge
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
test -e .env || (umask 077; cp .env.example .env)
```

Use `python -m pip install -e .` instead for development. A wheel includes the delivery plugin and manifest plus bridge migration resources; the cron installer does not require an editable checkout. No mandatory third-party Python runtime dependency is declared for the bridge. Hermes, media binaries, and build/development dependencies are separate.

Edit `.env` with actual paths, credentials, and exact stable actor IDs and room tokens. The bridge reads its process environment, not `.env` directly. A systemd EnvironmentFile can load this template; before shell sourcing it, quote whitespace, shell metacharacters, and JSON. See the [README foreground launch](../README.md#getting-started).

Set `TALK_BRIDGE_BIND=127.0.0.1` explicitly for a host-local reverse proxy. The runtime fallback without an explicit address is all interfaces. Expose only required routes through TLS; do not publish administrative diagnostics casually.

## Register a manual Talk bot

Nextcloud/Talk administration interfaces differ by version. Register a bot with:

- Webhook URL: `https://bridge.example.com/hook`.
- Shared secret: the same strong secret configured as `TALK_BOT_SECRET`.
- Bridge `NEXTCLOUD_URL`: the actual Nextcloud base URL, including any subpath.

Add the bot to the permitted room. Configure the exact stable actor ID exposed by authenticated Talk events, not a display name or a guessed prefix. The bridge verifies `X-Nextcloud-Talk-Random` / `X-Nextcloud-Talk-Signature` and signs replies with `X-Nextcloud-Talk-Bot-Random` / `X-Nextcloud-Talk-Bot-Signature`.

Do not make unsigned test webhooks pass by turning off verification. Use isolated fixtures for protocol tests, then verify a real signed reply from an authorized user.

## systemd user service

The supplied unit assumes `~/nextcloud-talk-hermes-bridge`, `.venv` inside that directory, and a protected `.env`. Review `WorkingDirectory`, `EnvironmentFile`, and `ExecStart` before installation. For a new, approved service:

```bash
mkdir -p ~/.config/systemd/user
cp systemd/nextcloud-talk-hermes-bridge.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now nextcloud-talk-hermes-bridge.service
systemctl --user status nextcloud-talk-hermes-bridge.service
```

The template sets `UMask=0077`, `NoNewPrivileges=true`, control-group shutdown, and restart on failure. It does not sandbox every Hermes tool. `NoNewPrivileges` can intentionally block sudo-based media helpers; prefer narrowly scoped read access through a mount/group rather than broadening sudo. User-manager startup after logout/reboot depends on host policy. Review that policy without changing unrelated services or profiles.

## Docker

Build from the repository:

```bash
docker build -t nextcloud-talk-hermes-bridge:local .
```

The default image is **bridge-only**. It includes ffmpeg, Poppler, OpenSSH client, and `sshpass`, but not a configured Hermes model runtime or whisper.cpp model. A healthy container cannot answer model requests until an approved compatible Hermes runtime and its native dependencies are available inside it.

Provision that runtime separately or build using `HERMES_REQUIREMENT` set to an immutable, operator-reviewed compatible requirement. A host executable path does not resolve inside the container. Never place provider credentials in image layers or build arguments.

Run as the image's UID/GID 10001. Persist `/nc_app_hermes_talk_bridge_data` and `/app/hermes-home`, with suitable ownership. Include the actual memory/cache locations in persistence planning; these may live under the container user's home unless explicitly configured. Review [privacy storage inventory](privacy.md#storage-inventory).

An example after preparing a container-specific protected environment file and persistent directories:

```bash
docker run --name nextcloud-talk-hermes-bridge \
  --env-file /path/to/protected/bridge.env \
  -e TALK_BRIDGE_BIND=0.0.0.0 \
  -p 127.0.0.1:8788:8788 \
  -v /srv/talk-bridge/state:/nc_app_hermes_talk_bridge_data \
  -v /srv/talk-bridge/hermes-home:/app/hermes-home \
  nextcloud-talk-hermes-bridge:local
```

Use Docker environment-file syntax, not shell export commands or shell quoting assumptions. The explicit internal bind prevents a source `.env` loopback setting from making the container inaccessible. A TLS reverse proxy on the host can reach the loopback-published port. The sample does not install Hermes, grant host data access, or mount a Docker socket.

Container CI builds linux/amd64 and linux/arm64 without automatic publication. Build success is separate from a real container run with Hermes, media, and AppAPI on each architecture.

## AppAPI external application

The repository includes an External App (ExApp) descriptor with app ID `hermes_talk_bridge` and packaging tools. See [AppAPI packaging](../EXAPP_SUBMISSION.md) for descriptors, artifacts, and signing. Packaging support is not a claim of an App Store listing or published container image.

For compatible AppAPI/Talk installations, enabling the ExApp calls `registerExAppTalkBot()` through AppAPI, saves the returned bot ID and secret under persistent state, and uses that secret for webhook verification and replies. The documented registration compatibility target is Talk/Spreed 24.0.5 or newer; verify the exact installed AppAPI/Talk routes before relying on provisioning. Disabling attempts unregistration and clears the saved registration only after success or a remote not-found response. Check `talk_bot_unregistered`; HTTP success alone does not prove removal. Manual bots can still use `TALK_BOT_SECRET`.

Keep `TALK_BOT_ROUTE=/hook`: the registration route is configurable, but the current receiver dispatches the fixed `/hook` path. Persist generated registration state across restarts. Inspect the `talk_bot_registered` response field; lifecycle HTTP success alone does not prove registration succeeded.

| Endpoint | Purpose |
| --- | --- |
| `GET /health`, `GET /heartbeat` | Basic JSON health; not a Hermes/provider test. |
| `GET /ready` | Bridge-runtime presence. |
| `POST /init` | Authenticated AppAPI initialization acknowledgment. |
| `PUT /enabled?enabled=1` or `0` | Authenticated registration/unregistration lifecycle. |
| `POST /hook` | Signed Talk webhook intake. |
| `POST /deliver` | Separately bearer-authenticated proactive delivery. |
| `GET /metrics`, `GET /diagnostics` | Administrative bearer-authenticated queue/limit summaries. |

## Validate before inviting users

Verify configuration denial cases, signature rejection, the intended profile/tool grants, a real signed reply, and storage permissions. Test only configured media backends. For cron, verify an automatic due-time run and destination receipt using [automation guidance](automation.md). A checkout, package install, health response, or plugin listing is not an end-to-end acceptance result.
