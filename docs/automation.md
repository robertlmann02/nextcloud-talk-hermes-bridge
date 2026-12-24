# Automation and native cron

[Back to README](../README.md) · [Configuration](configuration.md) · [Upgrade](upgrade.md)

## Proactive delivery

This administrator guide covers the default bridge's HTTP delivery endpoint and
the plugin's legacy cron-delivery mode. The experimental native adapter does not
use this endpoint or its bearer secret; see [native installation](native-installation.md).

`POST /deliver` posts a signed bot message without invoking Hermes. Configure `TALK_DELIVER_SECRET` separately from the Talk signing secret. Restrict the endpoint to trusted callers, use HTTPS across hosts, and keep credentials out of shell history, process listings, and logs.

The following request uses a placeholder, not a working credential. Use a protected HTTP-client configuration or secret store for production authentication.

```bash
curl --fail-with-body http://127.0.0.1:8788/deliver \
  -H 'Authorization: Bearer REPLACE_WITH_DELIVERY_SECRET' \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: daily-system-report-2026-01-01' \
  --data '{"room_token":"example-room-token","message":"Daily system report: review completed checks.","actor":"daily-system-report"}'
```

| Field | Meaning |
| --- | --- |
| `room_token` or `token` | Required destination room; bot membership and configured room policy must permit it. |
| `message` | Required text. |
| `actor` | Optional source label, not a user authorization grant. |
| `reply_to` / `replyTo` | Positive message ID to quote. |
| `thread_id` / `threadId` | Existing thread ID when not quoting a message. |
| `thread_title` / `threadTitle` | New thread title when not quoting; requires server thread support. |
| `silent` | Boolean notification suppression. |
| `delivery_id` | Caller-supplied stable idempotency key; also accepts the `Idempotency-Key` header. |
| `reference_id` / `referenceId` | Talk correlation ID; also used as the durable delivery key when no explicit delivery ID is provided. |

Use a unique stable delivery ID for each intended post and reuse it only for retries of that exact request. Without a caller ID, each request is a new delivery. A confirmed duplicate is not posted again; pending or ambiguous records require reconciliation rather than blind retry. Inspect `ok`, `status`, and HTTP status, then verify destination receipt. Do not interpret HTTP acceptance of an inbound webhook as completed model work.

Successful proactive posts are recorded in bridge context and compatible memory. This does not guarantee that an actor-isolated follow-up retrieves an unscoped automation message; test the intended user/profile route. Automated output may disclose information to all readers of its destination room.

For proactive bot posts, the bridge accepts HTTP 200 or 201 with a successful OCS receipt, even without a message ID. For compatibility, HTTP 201 with exactly the empty JSON object (`{}`) also confirms creation. An empty body, malformed response, HTTP 200 with `{}`, or explicit OCS failure does not confirm delivery. This rule applies to every part, including messages split at 32,000 characters. The bridge stops on the first unconfirmed part and records the full message in conversation history only after all parts are confirmed. Reconcile uncertain sends before trying again; earlier parts may already be visible.

## Native Hermes cron delivery

The package includes a `nextcloud_talk` platform plugin. It requires a separately configured compatible Hermes installation and gateway. Installing plugin files does not enable the plugin, start a gateway, or create jobs.

Audit the intended installation first:

```bash
nextcloud-talk-hermes-cron-install --hermes-repo /path/to/hermes-agent --dry-run
```

After reviewing the target and stopping the selected gateway with authorization:

```bash
nextcloud-talk-hermes-cron-install --hermes-repo /path/to/hermes-agent --apply
```

Set these in the **selected Hermes gateway's environment**, not only the bridge environment:

```dotenv
NEXTCLOUD_TALK_DELIVER_URL=http://127.0.0.1:8788/deliver
NEXTCLOUD_TALK_HOME_ROOM=example-room-token
NEXTCLOUD_TALK_DELIVER_SECRET=replace-with-bridge-delivery-secret
```

The URL must be reachable from the gateway's network namespace. In containers, gateway loopback is not the bridge container. Use a trusted internal route or HTTPS and restrict access.

Inspect the selected Hermes installation's CLI help. Where plugin admission is supported, list plugins for that profile and enable `nextcloud_talk-platform` only if that exact bundled ID is discovered and authorized. Follow [upgrade guidance](upgrade.md#newer-hermes-explicit-admission) for admission and rollback; do not manually alter enabled flags or another profile.

Once installed, admitted, and restarted with approval, a compatible Hermes CLI can create a job such as:

```bash
hermes --profile default cron create "0 8 * * *" "Write a daily system report using permitted tools." --deliver nextcloud_talk
```

Confirm syntax, timezone, model credentials, permissions, and schedule behavior in the actual Hermes installation before creating a production job. The bridge does not choose the scheduler's timezone or raise delegation budgets.

## Acceptance checklist

1. Verify a direct authorized `/deliver` request reaches the exact room.
2. Confirm the plugin is admitted in the intended profile and the gateway receives all three environment settings.
3. Create a bounded test job with an appropriate near-future schedule.
4. Wait for automatic due-time execution; inspect scheduler state, bridge delivery result, and actual room receipt.
5. Remove the test job through Hermes' supported controls and retain only sanitized evidence.

A plugin listing or manual post proves only that step, not end-to-end scheduling. Reconcile uncertain delivery or model work before retrying.
