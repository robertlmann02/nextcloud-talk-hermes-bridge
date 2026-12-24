# Nextcloud App Store packaging and publication

Nextcloud Talk Hermes Bridge is an independent Nextcloud External App
(ExApp) integration with Hermes Agent. It is not an official product of, or
endorsed by, Nextcloud, Nous Research, Honcho, or Plastic Labs. The MIT license,
Robert Mann's copyright/authorship, and legitimate credits are preserved.

This guide is for maintainers preparing distribution artifacts. For an existing
installation, use [installation](docs/installation.md) or [upgrade guidance](docs/upgrade.md).

## Listing presentation

**Name:** Nextcloud Talk Hermes Bridge
**Developer and maintainer:** MannIndustries
**Product category:** Self-hosted AI integration
**App ID:** `hermes_talk_bridge`
**Categories:** Integration, Social & communication, AI

**Short description:** Connect Nextcloud Talk with Hermes Agent for AI-powered
conversations, persistent memory, multimedia processing, and automated workflows.

In the default bridge mode, the application receives signed Nextcloud Talk bot
events, runs an administrator-configured Hermes profile through the query-file CLI
transport, and posts signed bot replies. Optional local memory context and Hermes persistence support ongoing
conversations. Image handling, voice transcription, PDF text extraction, and
metadata-only file search depend on configured tools, permissions, and file
access. The bundled native cron delivery plugin supports authenticated proactive
messages such as a daily system report. These are configurable capabilities, not
an assurance that every installation has a model, media tools, memory backend,
or scheduled jobs ready to use.

Optional experimental [Team Mode](docs/team-mode.md) provides bounded specialist
collaboration and draft-only handoffs in an explicitly authorized scope. It is off
by default and requires a compatible native Hermes runtime. Recurring team
assignments and external OAuth/MCP actions are not connected or enabled.

The default container supplies the bridge and delivery plugin, not a ready-to-run
model backend. Provision a compatible Hermes runtime and provider configuration
separately. No provider credentials or Nextcloud app passwords are bundled.
Independent persistence and retention settings require operator review.

## Distribution metadata

- Source: https://github.com/robertlmann02/nextcloud-talk-hermes-bridge
- Source version and image tag declared in metadata: `1.1.2`.
- Declared image: `ghcr.io/robertlmann02/nextcloud-talk-hermes-bridge:1.1.2`.
- Declared Nextcloud compatibility: 30–35; validate the intended server/AppAPI/Talk combination before publication.
- Requested AppAPI scopes: `TALK`, `TALK_BOT`, `FILES`.

A declared tag or version is not evidence that an image, GitHub release, or App
Store update has been published or verified. The metadata tarball contains
`appinfo`, release documentation, and `docs`; the runtime is delivered separately
as an AppAPI-managed image. See the [developer guide](docs/developer-guide.md#packaging-boundaries)
for payload coverage.

## Endpoints and trust boundaries

| Endpoint | Purpose | Boundary |
| --- | --- | --- |
| `GET /health` | Local health probe | Keep output minimal and nonsecret. |
| `GET /heartbeat` | AppAPI health/status | Not proof of model readiness. |
| `POST /init` | AppAPI initialization | Verify the actual authenticated lifecycle in staging. |
| `PUT /enabled?enabled=1|0` | AppAPI enable/disable lifecycle | May provision a Talk bot; require the actual AppAPI credential contract. |
| `POST /hook` | Talk bot webhook | Verify signed Talk headers before admission. |
| `POST /deliver` | Proactive message delivery | Require its independent bearer secret. |

The declared public proxy route is routing, not caller authorization. Test both
unauthenticated rejection and a legitimate authenticated AppAPI lifecycle before
release. Bot secrets may be AppAPI-provisioned or manually configured for legacy
registrations. Do not expose secrets through diagnostics.

Fresh-install toolsets are `web,vision`; YOLO, hook acceptance, and conversation
diagnostics are off. Operators must configure stable actor/room admission and
review per-user policy intersections. Logging off does not disable queue/state,
room history, local memory, or native Hermes sessions. See
[operator policy](docs/operator-policy.md) and [security guidance](SECURITY.md).
The SDK callback modules and top-level artifact helpers are not wired into the
public CLI execution path; their presence does not establish native callback or
artifact-delivery integration. The separately selected experimental native gateway
adapter has different integration boundaries; see [native installation](docs/native-installation.md)
and [native feature status](docs/native-feature-status.md). It is not enabled by
the AppAPI metadata or the default container.

## Verification and release gates

1. Use an isolated environment with disposable `HOME`, `HERMES_HOME`, and `TMPDIR`,
   fake Hermes executables, and no provider credentials. Run syntax, regression,
   Python package, and unsigned metadata packaging checks:

   ```sh
   python -m compileall -q nextcloud_talk_hermes_bridge hermes_plugins
   python -m unittest discover -s tests -q
   python -m build
   python scripts/build_appstore_package.py --allow-unsigned
   docker build -t nextcloud-talk-hermes-bridge:local .
   ```

2. Verify runtime provisioning and authenticated lifecycle behavior on a disposable
   staging installation. Record exact checks/results and unsupported combinations.
   A successful package build is not a live-deployment acceptance test.
3. Finish all documentation and metadata before signing. Extract the unsigned
   package into a clean private staging directory. It deliberately omits
   `appinfo/signature.json`, even if the checkout contains a historical signature.
   Never sign the repository root: `.git`, build outputs, and unrelated files must
   not enter the signed payload.
4. Use the established official certificate and retained private key with
   `occ integrity:sign-app --privateKey=... --certificate=... --path=...` against
   that exact stage. Keep keys, credential locations, and signing output private.
   Inspect coverage and verify the certificate/key match without printing key
   material. The repository helper targets its checkout root; do not run it on a
   live checkout as a substitute for clean-stage signing.
5. Verify the signed stage with `occ integrity:check-app` on a disposable Nextcloud
   installation. The package builder checks file-hash coverage, not certificate
   trust or cryptographic validity. Historical signatures do not validate modified
   bytes. If official verification is unavailable, report the gate explicitly and
   do not claim a verified signed distribution.
6. Only with separate publication authorization, publish the verified versioned
   image and exact signed tarball, SHA256 checksum, and verified SHA512 release
   signature. Check public download bytes against the local artifact. Preserve
   historical assets; do not replace them to conceal a changed payload.
7. App Store submission is a separate authorized action using the publisher's
   credentials. Submit the exact public release URL and tarball signature through
   the App Store releases API, then read back the public listing and supported
   platform pages. Source publication does not update the App Store automatically.

See Nextcloud's official [code-signing documentation](https://docs.nextcloud.com/server/stable/developer_manual/app_publishing_maintenance/code_signing.html).
No release, image publication, or App Store submission is performed by these
instructions or by building a local verification artifact.
