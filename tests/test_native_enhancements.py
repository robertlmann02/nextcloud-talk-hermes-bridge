"""Controlled native reaction/lifecycle/thread contracts; no live Talk claims."""

import hashlib
import hmac
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import pytest

from nextcloud_talk_hermes_bridge.artifacts import Scope
from nextcloud_talk_hermes_bridge.native_config import NativeConfig
from nextcloud_talk_hermes_bridge.native_transport import NativeTransport, extract_text
from nextcloud_talk_hermes_bridge.talk_client import PrivateTalkClient, TransportError
from tests.test_native_transport import native_extra as native_extra_fixture
from tests.test_native_transport import payload, post

native_extra = native_extra_fixture


def make_client():
    return PrivateTalkClient(
        "https://cloud.example.invalid",
        Scope("actor", "room", "owner", "job"),
        owner_username="owner",
        owner_password="fixture",
        bot_secret="fixture-secret",
    )


@pytest.mark.parametrize("remove,verb", [(False, "POST"), (True, "DELETE")])
def test_bot_reaction_uses_own_signed_identity(remove, verb):
    client = make_client()
    body = json.dumps({"ocs": {"meta": {"statuscode": 100, "status": "ok"}, "data": None}}).encode()
    with patch.object(client, "_request", return_value=body) as request:
        assert client.set_reaction("7", "✅", remove=remove) == {"ok": True}
        args, kwargs = request.call_args
        assert args[0] == verb and args[1].endswith("/bot/room/reaction/7")
        assert urllib.parse.parse_qs(args[2].decode()) == {"reaction": ["✅"]}
        headers = args[3]
        expected = hmac.new(
            b"fixture-secret", (headers["X-Nextcloud-Talk-Bot-Random"] + "✅").encode(), hashlib.sha256
        ).hexdigest()
        assert headers["X-Nextcloud-Talk-Bot-Signature"] == expected
        assert "Authorization" not in headers
        assert kwargs["accepted"] == ((200,) if remove else (200, 201))


@pytest.mark.parametrize(
    "mid,emoji", [(True, "✅"), ("007", "✅"), ("../7", "✅"), ("0", "✅"), ("7", ""), ("7", "x" * 129), ("7", "\n")]
)
def test_invalid_reaction_never_contacts_server(mid, emoji):
    client = make_client()
    with patch.object(client, "_request") as request:
        with pytest.raises(TransportError, match="reaction_fields_invalid"):
            client.set_reaction(mid, emoji)
        request.assert_not_called()


@pytest.mark.parametrize("kind", ["Join", "Leave", "Create"])
def test_signed_bot_notifications_acknowledged_without_work(native_extra, kind):
    calls = []
    transport = NativeTransport(NativeConfig.from_extra(native_extra), lambda *args: calls.append(args))
    transport.start()
    data = {"type": kind, "actor": {"id": "bots/bot-" + "a" * 40}, "object": {"type": "Collection", "id": "room"}}
    if kind == "Create":
        data = payload()
        data["actor"]["id"] = "bots/bot-" + "a" * 40
    try:
        assert post(transport, data) == (200, {"ignored": True})
        assert post(transport, data, secret="wrong")[0] == 401
        assert calls == [] and transport.runtime.queue.list() == []
        if kind == "Create":
            data["target"]["id"] = "other"
        else:
            data["object"]["id"] = "other"
        assert post(transport, data)[0] == 403
    finally:
        assert transport.close()


def test_thread_and_silent_fields_are_ledgered_and_forwarded(native_extra):
    calls = []

    class Client:
        def post(self, message, **kwargs):
            calls.append(kwargs)
            return {"message_id": 31}

    transport = NativeTransport(
        NativeConfig.from_extra(native_extra), lambda *args: None, client_factory=lambda scope: Client()
    )
    transport.start()
    try:
        assert (
            transport.send_text(
                "room", "answer", thread_id=7, thread_title="Topic", silent=True, delivery_id="fixture"
            )["message_id"]
            == "31"
        )
        assert calls[0]["thread_id"] == 7 and calls[0]["thread_title"] == "Topic" and calls[0]["silent"] is True
        with pytest.raises(ValueError, match="native_thread_fields_invalid"):
            transport.send_text("room", "answer", thread_id=True)
        assert len(calls) == 1
    finally:
        assert transport.close()


def test_actual_base_status_hooks_swap_only_own_reaction(native_extra):
    import asyncio

    pytest.importorskip("gateway.platforms.base")
    asyncio.run(_exercise_actual_base_status_hooks(native_extra))


async def _exercise_actual_base_status_hooks(native_extra):
    pytest.importorskip("gateway.platforms.base")
    from gateway.config import PlatformConfig
    from gateway.platforms.base import ProcessingOutcome

    from hermes_plugins.nextcloud_talk.native_adapter import NextcloudTalkAdapter

    state = set()
    secret = native_extra["native"]["TALK_BOT_SECRET"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.change(False)

        def do_DELETE(self):
            self.change(True)

        def change(self, remove):
            fields = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            reaction = fields["reaction"][0]
            rnd = self.headers["X-Nextcloud-Talk-Bot-Random"]
            expected = hmac.new(secret.encode(), (rnd + reaction).encode(), hashlib.sha256).hexdigest()
            assert self.headers["X-Nextcloud-Talk-Bot-Signature"] == expected
            assert self.path.endswith("/bot/room/reaction/7")
            if remove:
                state.discard(reaction)
            else:
                state.add(reaction)
            data = json.dumps({"ocs": {"meta": {"statuscode": 100, "status": "ok"}, "data": None}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    native_extra["native"].update(
        {
            "TALK_NATIVE_REACTIONS": "1",
            "TALK_NATIVE_ALLOW_LOOPBACK_HTTP": "1",
            "NEXTCLOUD_URL": f"http://127.0.0.1:{server.server_port}",
        }
    )
    adapter = NextcloudTalkAdapter(PlatformConfig(extra=native_extra))
    try:
        await adapter.connect()
        event = adapter.build_native_event(extract_text(payload()))
        await adapter.on_processing_start(event)
        assert state == {"👀"}
        await adapter.on_processing_complete(event, ProcessingOutcome.SUCCESS)
        assert state == {"✅"} and adapter._status_reactions == {}
        with pytest.raises(PermissionError):
            await adapter._add_reaction("other", "7", "✅")
    finally:
        await adapter.disconnect()
        server.shutdown()
        server.server_close()
        thread.join(3)
