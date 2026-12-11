# Hermes Talk Bridge Nextcloud App Store submission notes

Hermes Talk Bridge is packaged as a Nextcloud External App (ExApp) using AppAPI. The App Store tarball contains the Nextcloud metadata (`appinfo/info.xml`) and release documentation; the runtime is delivered as an AppAPI-managed Docker image.

## App Store metadata

- App ID: `hermes_talk_bridge`
- Name: Hermes Talk Bridge
- Categories: Integration, Social & communication, AI
- Source repository: https://github.com/robertlmann02/nextcloud-talk-hermes-bridge
- Docker image: `ghcr.io/robertlmann02/nextcloud-talk-hermes-bridge:1.1.0 (candidate; not published)`
- Required AppAPI scopes: `TALK`, `TALK_BOT`, `FILES`
- Public proxy routes declared for `/health`, `/heartbeat`, `/init`, `/enabled`, `/hook`, and `/deliver`; `/hook` requires signed Talk bot webhooks and `/deliver` requires its separate bearer secret.

## Data flow

1. Nextcloud Talk sends signed bot webhook events to `/hook`.
2. The bridge verifies the Talk signature using its AppAPI-provisioned Talk bot secret or the configured legacy/manual secret fallback.
3. The bridge runs `hermes chat -q` with the configured profile/toolsets.
4. The bridge posts the final response back through the Talk bot API using signed bot headers.

No LLM provider credentials are bundled. Administrators configure Hermes provider credentials in the container environment/persistent storage they control. Optional document context and voice transcription features are off unless configured by environment variables.

## AppAPI endpoints

- `GET /heartbeat`: returns JSON health/status for AppAPI.
- `POST /init`: acknowledges AppAPI initialization.
- `PUT /enabled?enabled=1|0`: acknowledges enable/disable lifecycle events.
- `POST /hook`: receives Nextcloud Talk bot webhooks.
- `GET /health`: simple health endpoint for local probes.
- `POST /deliver`: authenticated proactive delivery; independent bearer secret required.

## Candidate status

Fresh-install toolsets are `web,vision`; YOLO, hook acceptance and conversation
diagnostics are off. Operators must configure stable actor/room admission and
may narrow grants using `TALK_POLICY_USERS`. Diagnostic logging off does not
turn off state, memory or native Hermes persistence. See
[operator policy](docs/operator-policy.md). SDK callback modules are not yet the
public bridge's wired execution transport.

No 1.1.0 image, signed archive or App Store publication is asserted. The default Docker image contains the bridge and bundled delivery plugin but deliberately requires an operator-provisioned, compatibility-tested Hermes runtime. See docs/installation.md. Do not submit bridge-only images as production-ready backends. Existing signatures cover historical bytes, not this candidate.

Mutating lifecycle calls must pass AppAPI authentication before registering bots or changing state. Public proxy exposure is routing, not authorization. Verify rejection of unauthenticated calls and a real authenticated AppAPI lifecycle on a staging server before release.

## Release process (separate approval required)

1. Build and smoke-test locally before release:

   ```bash
   python -m compileall nextcloud_talk_hermes_bridge
   python -m unittest discover -s tests -q
   python scripts/build_appstore_package.py --allow-unsigned
   docker build -t nextcloud-talk-hermes-bridge:local .
   ```

2. Publish the Docker image to GHCR for the version in `appinfo/info.xml`.
3. For GitHub/source releases or pre-review testing, `scripts/build_appstore_package.py --allow-unsigned` deliberately omits the signature, including any stale signature from an earlier version.
4. For final Nextcloud App Store upload, sign the final metadata/documentation payload with the official `hermes_talk_bridge` certificate, then build with `scripts/build_appstore_package.py`. The builder rejects changed, missing, or unlisted payload hashes. Verify cryptographic integrity with `occ integrity:check-app` on an extracted final tarball; a transport checksum alone is not enough.
5. Publish the exact signed tarball at a public GitHub release URL, create and verify its SHA512 release signature, and submit it through the App Store releases API using the publisher's own credentials. Verify the public App Store listing separately; a GitHub release does not update it automatically.

Unsigned pre-review/testing artifact:

```bash
python scripts/build_appstore_package.py --allow-unsigned
```