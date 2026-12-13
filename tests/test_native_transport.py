"""Localhost transport/durable-queue tests; no Hermes or model required."""

import hashlib
import hmac
import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from nextcloud_talk_hermes_bridge.native_config import NativeConfig
from nextcloud_talk_hermes_bridge.native_transport import NativeTransport
from nextcloud_talk_hermes_bridge.runtime import ExecutionUncertain


@pytest.fixture
def native_extra(tmp_path):
    return {
        "native": {
            "TALK_BOT_SECRET": "local-test-secret",
            "NEXTCLOUD_URL": "https://cloud.invalid",
            "NEXTCLOUD_USER": "owner",
            "NEXTCLOUD_PASSWORD": "test-only",
            "TALK_BRIDGE_STATE_DIR": str(tmp_path),
            "HERMES_PROFILE": "sandbox",
            "TALK_ALLOWED_ROOMS": "room",
            "TALK_AUTHORIZED_USERS": "actor",
            "TALK_WORKERS": "1",
            "TALK_NATIVE_LISTEN_PORT": "0",
            "TALK_NATIVE_COMPLETION_TIMEOUT": "1",
            "TALK_NATIVE_DRAIN_TIMEOUT": "1",
            "HERMES_TOOLSETS": "web",
        }
    }


def payload(mid=7, actor="actor"):
    return {
        "type": "Create",
        "actor": {"id": "users/" + actor, "name": "Display"},
        "object": {"id": mid, "type": "Note", "content": "hello"},
        "target": {"id": "room"},
    }


def post(transport, event=None, *, raw=None, secret="local-test-secret", path="/hook"):
    raw = json.dumps(event or payload()).encode() if raw is None else raw
    rnd = "fixture-random"
    signature = hmac.new(secret.encode(), rnd.encode() + raw, hashlib.sha256).hexdigest()
    conn = http.client.HTTPConnection(*transport.address, timeout=3)
    conn.request(
        "POST",
        path,
        raw,
        {"Content-Type": "application/json", "X-Nextcloud-Talk-Random": rnd, "X-Nextcloud-Talk-Signature": signature},
    )
    response = conn.getresponse()
    result = response.status, json.loads(response.read())
    conn.close()
    return result


def wait_job(transport, job_id, states):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        row = transport.runtime.queue.get(job_id)
        if row["state"] in states:
            return row
        time.sleep(0.01)
    pytest.fail("job did not settle: " + str(row["state"]))


def test_signed_listener_durable_dedupe_and_recovery(native_extra):
    calls = []
    transport = NativeTransport(NativeConfig.from_extra(native_extra), lambda event, execution: calls.append(event))
    transport.start()
    try:
        code, first = post(transport)
        assert code == 202
        assert wait_job(transport, first["job_id"], {"succeeded"})["state"] == "succeeded"
        code, duplicate = post(transport)
        assert code == 202 and duplicate["duplicate"]
        assert duplicate["job_id"] == first["job_id"] and len(calls) == 1
    finally:
        assert transport.close()
    restored = NativeTransport(NativeConfig.from_extra(native_extra), lambda *args: pytest.fail("replayed"))
    restored.start()
    try:
        code, duplicate = post(restored)
        assert code == 202 and duplicate["duplicate"] and duplicate["state"] == "succeeded"
    finally:
        assert restored.close()


def test_auth_policy_json_and_body_boundaries(native_extra):
    transport = NativeTransport(NativeConfig.from_extra(native_extra), lambda *args: None)
    transport.start()
    try:
        assert post(transport, secret="wrong")[0] == 401
        assert post(transport, payload(actor="other"))[0] == 403
        assert post(transport, raw=b'{"type":"Create","type":"Create"}')[0] == 400
        assert post(transport, raw=b"[")[0] == 400
        assert post(transport, path="/deliver")[0] == 404
        unsupported = payload()
        unsupported["type"] = "Like"
        assert post(transport, unsupported)[0] == 400
        unsupported = payload()
        unsupported["object"]["content"] = json.dumps({"message": "file_shared"})
        assert post(transport, unsupported)[0] == 400
        unsupported = payload()
        unsupported["object"]["content"] = "/cancel arbitrary-job"
        assert post(transport, unsupported)[0] == 400
        conn = http.client.HTTPConnection(*transport.address, timeout=3)
        conn.request("POST", "/hook", headers={"Content-Length": "999999999"})
        response = conn.getresponse()
        assert response.status == 400
        response.read()
        conn.close()
        assert transport.runtime.queue.list() == []
    finally:
        assert transport.close()


def test_signed_real_outbound_receipt_and_no_retry(native_extra):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_POST(self):
            from urllib.parse import parse_qs

            body = self.rfile.read(int(self.headers["Content-Length"]))
            fields = parse_qs(body.decode())
            rnd = self.headers["X-Nextcloud-Talk-Bot-Random"]
            expected = hmac.new(b"local-test-secret", (rnd + fields["message"][0]).encode(), hashlib.sha256).hexdigest()
            assert hmac.compare_digest(expected, self.headers["X-Nextcloud-Talk-Bot-Signature"])
            requests.append((self.path, fields))
            data = {"id": 92} if fields["message"] == ["confirmed"] else None
            result = json.dumps({"ocs": {"meta": {"status": "ok", "statuscode": 200}, "data": data}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(result)))
            self.end_headers()
            self.wfile.write(result)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    native_extra["native"].update(
        NEXTCLOUD_URL="http://127.0.0.1:" + str(server.server_port), TALK_NATIVE_ALLOW_LOOPBACK_HTTP="1"
    )
    transport = NativeTransport(NativeConfig.from_extra(native_extra), lambda *args: None)
    transport.start()
    try:
        assert transport.send_text("room", "confirmed", reply_to=7, delivery_id="one") == {"message_id": "92"}
        assert requests[0][1]["replyTo"] == ["7"]
        assert transport.runtime.queue.get_delivery("native:one")["state"] == "sent"
        with pytest.raises(ExecutionUncertain):
            transport.send_text("room", "uncertain", delivery_id="two")
        with pytest.raises(ExecutionUncertain):
            transport.send_text("room", "uncertain", delivery_id="two")
        assert len(requests) == 2
        assert transport.runtime.queue.get_delivery("native:two")["state"] == "ambiguous"
        with pytest.raises(PermissionError):
            transport.send_text("not-allowed", "confirmed")
        assert len(requests) == 2
    finally:
        transport.close()
        server.shutdown()
        server.server_close()
        thread.join()


def test_config_instance_bound_and_missing_keys(native_extra, monkeypatch):
    monkeypatch.setenv("HERMES_PROFILE", "ambient-not-used")
    config = NativeConfig.from_extra(native_extra)
    native_extra["native"]["HERMES_PROFILE"] = "changed"
    assert config.env["HERMES_PROFILE"] == "sandbox"
    assert "test-only" not in repr(config)
    with pytest.raises(ValueError):
        NativeConfig.from_extra({})
    native_extra["native"]["TALK_BRIDGE_STATE_DIR"] = "relative"
    with pytest.raises(ValueError):
        NativeConfig.from_extra(native_extra)


def test_interrupted_recovery_is_review_fenced_not_replayed(native_extra):
    transport = NativeTransport(NativeConfig.from_extra(native_extra), lambda *args: pytest.fail("replayed"))
    transport.start(start_workers=False)
    status, accepted = post(transport)
    assert status == 202
    assert transport.runtime.queue.claim("old-owner")["id"] == accepted["job_id"]
    assert transport.close()
    restored = NativeTransport(NativeConfig.from_extra(native_extra), lambda *args: pytest.fail("replayed"))
    restored.start()
    try:
        row = restored.runtime.queue.get(accepted["job_id"])
        assert row["state"] == "interrupted" and row["needs_review"]
        _, duplicate = post(restored)
        assert duplicate["duplicate"] and duplicate["state"] == "interrupted"
    finally:
        assert restored.close()


def test_rate_limit_and_connection_bound(native_extra):
    native_extra["native"].update(TALK_RATE_LIMIT_PER_MINUTE="1", TALK_HTTP_MAX_CONNECTIONS="1")
    transport = NativeTransport(NativeConfig.from_extra(native_extra), lambda *args: None)
    transport.start()
    try:
        assert post(transport)[0] == 202
        assert post(transport)[0] == 429
        assert transport.server.request_queue_size == 1
        assert transport.server._read_timeout == 15
    finally:
        assert transport.close()


def test_changed_payload_same_identity_conflicts_without_second_execution(native_extra):
    calls = []
    transport = NativeTransport(NativeConfig.from_extra(native_extra), lambda event, execution: calls.append(event))
    transport.start()
    try:
        status, first = post(transport)
        assert status == 202
        wait_job(transport, first["job_id"], {"succeeded"})
        changed = payload()
        changed["object"]["content"] = "changed content under same message ID"
        assert post(transport, changed)[0] == 409
        assert len(calls) == 1
        assert transport.runtime.queue.get(first["job_id"])["payload"]["event"]["message"] == "hello"
    finally:
        assert transport.close()


@pytest.mark.parametrize("field", ["TALK_ALLOWED_ROOMS", "TALK_AUTHORIZED_USERS"])
def test_empty_native_allowlist_is_not_valid_configuration(native_extra, field):
    native_extra["native"][field] = ",,,"
    with pytest.raises(ValueError, match="explicit_rooms_and_actors"):
        NativeConfig.from_extra(native_extra)


def test_null_post_receipt_reads_back_without_a_second_post(native_extra):
    from nextcloud_talk_hermes_bridge.talk_client import TransportError

    calls = []

    class Client:
        def post(self, message, **fields):
            calls.append(("post", message, fields["reference_id"]))
            raise TransportError("post_receipt_unconfirmed")

        def resolve_post_receipt(self, reference, message):
            calls.append(("read", message, reference))
            return {"message_id": 77}

    transport = NativeTransport(
        NativeConfig.from_extra(native_extra), lambda *args: None, client_factory=lambda scope: Client()
    )
    transport.start()
    try:
        assert transport.send_text("room", "fixture", delivery_id="stable") == {"message_id": "77"}
        assert [c[0] for c in calls] == ["post", "read"]
        assert calls[0][2] == calls[1][2]
        assert transport.runtime.queue.get_delivery("native:stable")["state"] == "sent"
    finally:
        assert transport.close()
