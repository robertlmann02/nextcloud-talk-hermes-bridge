"""Processing reactions on the existing bridge path, not just native mode."""

import threading
from types import SimpleNamespace

import pytest

from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime, ExecutionUncertain


@pytest.mark.parametrize(
    "enabled,fail,cancelled,broken",
    [
        (True, False, False, False),
        (True, True, False, False),
        (False, False, False, False),
        (True, False, True, False),
        (True, False, False, True),
    ],
)
def test_runtime_processing_reactions_preserve_handler_result(tmp_path, enabled, fail, cancelled, broken):
    calls = []
    handled = []

    def react(room, mid, emoji, **fields):
        calls.append((room, mid, emoji, fields))
        if broken:
            raise OSError("fixture outage")
        return True

    def handle(event):
        handled.append(event)
        if fail:
            raise ExecutionUncertain("fixture uncertainty")

    adapter = SimpleNamespace(HERMES_PROFILE="default", handle=handle, react=react)
    env = {
        "TALK_BRIDGE_STATE_DIR": str(tmp_path),
        "TALK_ALLOWED_ROOMS": "room",
        "TALK_AUTHORIZED_USERS": "actor",
        "HERMES_TOOLSETS": "",
        "TALK_PROCESSING_REACTIONS": "1" if enabled else "0",
    }
    runtime = BridgeRuntime(adapter, env=env, start_workers=False)
    event = {"token": "room", "actor_user_id": "actor", "message_id": 7, "message": "fixture"}
    stop = threading.Event()
    if cancelled:
        stop.set()
    try:
        receipt = runtime.accept(event, b"fixture")
        job = runtime.queue.claim("fixture")
        assert job["id"] == receipt["job_id"]
        if fail:
            with pytest.raises(ExecutionUncertain, match="fixture uncertainty"):
                runtime._execute(job, stop)
        else:
            assert runtime._execute(job, stop) == {"ok": True}
        assert len(handled) == 1
        if not enabled or cancelled:
            assert calls == []
        elif broken:
            assert calls == [("room", 7, "👀", {})]
        else:
            assert calls == [
                ("room", 7, "👀", {}),
                ("room", 7, "👀", {"remove": True}),
                ("room", 7, "❌" if fail else "✅", {}),
            ]
    finally:
        assert runtime.close()


def test_rejected_actor_has_no_reaction_or_handler(tmp_path):
    calls = []
    adapter = SimpleNamespace(
        HERMES_PROFILE="default",
        handle=lambda event: calls.append("handle"),
        react=lambda *args, **kwargs: calls.append("reaction"),
    )
    runtime = BridgeRuntime(
        adapter,
        env={
            "TALK_BRIDGE_STATE_DIR": str(tmp_path),
            "TALK_ALLOWED_ROOMS": "room",
            "TALK_AUTHORIZED_USERS": "actor",
            "TALK_PROCESSING_REACTIONS": "1",
        },
        start_workers=False,
    )
    try:
        with pytest.raises(PermissionError):
            runtime._execute(
                {
                    "id": "fixture",
                    "payload": {
                        "event": {"token": "room", "actor_user_id": "foreign", "message_id": 7, "message": "fixture"}
                    },
                },
                threading.Event(),
            )
        assert calls == []
    finally:
        assert runtime.close()
