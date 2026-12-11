"""Loopback HTTP integration: verify real request/signature/response transport."""
import contextlib
import hashlib
import hmac
import importlib
import json
import queue
import threading
import tempfile
from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime
from nextcloud_talk_hermes_bridge.server import BoundedHTTPServer
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.bridge = importlib.import_module("nextcloud_talk_hermes_bridge.bridge")
        self.secret = "TEST-ONLY-TRANSPORT-SECRET"
        self.received = queue.Queue()
        received, secret = self.received, self.secret

        class NextcloudFixture(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                fields = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                message = fields.get("message", [""])[0]
                random = self.headers.get("X-Nextcloud-Talk-Bot-Random", "")
                expected = hmac.new(secret.encode(), (random + message).encode(), hashlib.sha256).hexdigest()
                valid = hmac.compare_digest(expected, self.headers.get("X-Nextcloud-Talk-Bot-Signature", ""))
                received.put({"message": message, "valid_signature": valid, "path": self.path})
                body = json.dumps({"ocs": {"meta": {"statuscode": 100}, "data": {"id": 9001}}}).encode()
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.nextcloud = ThreadingHTTPServer(("127.0.0.1", 0), NextcloudFixture)
        self.stack = contextlib.ExitStack()
        self.stack.enter_context(mock.patch.object(self.bridge, "NEXTCLOUD_URL", f"http://127.0.0.1:{self.nextcloud.server_port}"))
        self.stack.enter_context(mock.patch.object(self.bridge, "talk_bot_secret", return_value=self.secret))
        self.stack.enter_context(mock.patch.object(self.bridge, "DELIVER_SECRET", "TEST-ONLY-DELIVERY-SECRET"))
        self.stack.enter_context(mock.patch.dict(self.bridge.os.environ, {
            "TALK_DELIVER_SECRET": "TEST-ONLY-DELIVERY-SECRET", "TALK_RECEIVED_REACTION": "",
        }))
        for name in ["log", "append_turn", "sync_local_memory_message"]:
            self.stack.enter_context(mock.patch.object(self.bridge, name))
        self.temporary = tempfile.TemporaryDirectory()
        self.runtime = BridgeRuntime(self.bridge, env={"TALK_BRIDGE_STATE_DIR": self.temporary.name,
                                     "TALK_POLICY_MODE": "legacy", "TALK_USER_ISOLATION": "0"})
        self.server = BoundedHTTPServer(("127.0.0.1", 0), self.bridge.Handler,
                                        max_connections=4, read_timeout=3)
        self.server.runtime = self.runtime
        self.threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in [self.nextcloud, self.server]]
        for t in self.threads:
            t.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.runtime.close()
        for s in [self.server, self.nextcloud]:
            s.shutdown()
            s.server_close()
        for t in self.threads:
            t.join(timeout=3)
        self.stack.close()
        self.temporary.cleanup()

    def test_unsigned_webhook_is_rejected_over_http(self):
        req = urllib.request.Request(self.base + "/hook", data=b"{}")
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req, timeout=3)
        self.assertEqual(error.exception.code, 401)
        error.exception.close()
        self.assertTrue(self.received.empty())

    def test_signed_version_request_posts_signed_reply_over_http(self):
        raw = json.dumps({
            "type": "Create", "actor": {"id": "users/alex", "name": "Alex"},
            "object": {"type": "Note", "id": 42, "content": json.dumps({"message": "/version"})},
            "target": {"id": "transport-test-room"},
        }).encode()
        nonce = "TEST-ONLY-NONCE"
        signature = hmac.new(self.secret.encode(), nonce.encode() + raw, hashlib.sha256).hexdigest()
        req = urllib.request.Request(self.base + "/hook", data=raw, headers={
            "Content-Type": "application/json", "X-Nextcloud-Talk-Random": nonce,
            "X-Nextcloud-Talk-Signature": signature,
        })
        with urllib.request.urlopen(req, timeout=3) as response:
            self.assertEqual(response.status, 202)
        post = self.received.get(timeout=3)
        self.assertTrue(post["valid_signature"])
        self.assertIn(self.bridge.APP_VERSION, post["message"])
        self.assertIn("transport-test-room", post["path"])

    def test_authenticated_delivery_completes_both_http_hops(self):
        req = urllib.request.Request(self.base + "/deliver", data=json.dumps({
            "room_token": "transport-test-room", "message": "CONTROLLED-TRANSPORT-RESULT",
        }).encode(), headers={"Content-Type": "application/json", "Authorization": "Bearer TEST-ONLY-DELIVERY-SECRET"})
        with urllib.request.urlopen(req, timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.load(response)["post_status"], 201)
        post = self.received.get(timeout=3)
        self.assertTrue(post["valid_signature"])
        self.assertEqual(post["message"], "CONTROLLED-TRANSPORT-RESULT")


if __name__ == "__main__":
    unittest.main()
