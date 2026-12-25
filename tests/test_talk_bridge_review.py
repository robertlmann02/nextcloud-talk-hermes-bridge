"""Offline regression checks for Nextcloud Talk Hermes Bridge, reviewed at cb765ac.

Run from the repository root with a clean test environment and pytest installed.
    python -m pytest -q /path/to/test_talk_bridge_review.py
The tests assert the desired behavior. Failures are expected on the reviewed version.
Uses temporary state, synthetic identities and fake network, model and Kanban services.
"""

import json
import sys
import threading
import time
from unittest.mock import MagicMock, Mock

import pytest

from nextcloud_talk_hermes_bridge import bridge
from nextcloud_talk_hermes_bridge.hermes_client import HermesResult
from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime


def event(text, message_id=1, actor="alice"):
    return {
        "token": "room",
        "actor_user_id": actor,
        "actor_id": "users/" + actor,
        "actor_identity": actor,
        "actor_name": actor,
        "message_id": message_id,
        "message": text,
    }


def accept(runtime, text, message_id=1, actor="alice"):
    message = event(text, message_id, actor)
    return runtime.accept(message, json.dumps(message).encode())


def wait_for(predicate, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    pytest.fail("Timed out waiting for the local test worker")


def settle(rt, receipt):
    def get():
        return rt.queue.get(receipt["job_id"])

    wait_for(lambda: get()["state"] in {"failed", "succeeded", "cancelled"})
    return get()


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    env = {
        "TALK_BRIDGE_STATE_DIR": str(tmp_path / "state"),
        "TALK_POLICY_MODE": "secure",
        "TALK_ALLOWED_ROOMS": "room",
        "TALK_AUTHORIZED_USERS": "alice",
        "HERMES_PROFILE": "fixture",
        "HERMES_TOOLSETS": "web",
        "TALK_WORKERS": "1",
        "NEXTCLOUD_URL": "https://cloud.example.test",
        "HERMES_HOME": str(tmp_path / "home"),
        "TALK_CONTEXT_DIR": str(tmp_path / "context"),
        "TALK_LOCAL_MEMORY_CONTEXT": "0",
        "TALK_CONTEXT_INCLUDE_HISTORY": "1",
        "TALK_MEMORY_DB_PATH": str(tmp_path / "memory.db"),
        "TALK_MAX_PENDING_JOBS": "128",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(bridge, "log", Mock())
    monkeypatch.setattr(bridge, "acknowledge_received", Mock())
    monkeypatch.setattr(bridge, "react", Mock(return_value=True))
    monkeypatch.setattr(bridge, "talk_bot_secret", lambda: "fixture-only")
    monkeypatch.setattr(bridge, "build_nextcloud_ai_context", Mock(return_value=""))
    monkeypatch.setattr(bridge.urllib.request, "urlopen", Mock(side_effect=AssertionError("No network")))
    client = Mock()
    client.run.return_value = HermesResult(0, json.dumps(dict(type='result', exit_code=0, text='Fixture reply')))
    monkeypatch.setattr(bridge.HermesClient, "from_env", Mock(return_value=client))
    return env


@pytest.fixture
def room(isolated, monkeypatch):
    monkeypatch.setattr(bridge, "post", Mock(return_value=201))
    runtime = BridgeRuntime(bridge, env=isolated)
    try:
        yield runtime
    finally:
        runtime.close()


def test_explicit_reset_still_works(isolated):
    assert bridge._extract_slash_command("/new") == ("new", "")
    assert bridge._extract_slash_command("/reset") == ("reset", "")


def test_prose_does_not_clear_a_conversation(room, monkeypatch):
    ask = Mock(return_value="Draft ready")
    monkeypatch.setattr(bridge, "ask", ask)
    reset = Mock(wraps=bridge.reset_context)
    monkeypatch.setattr(bridge, "reset_context", reset)
    assert settle(room, accept(room, "Draft a release note"))["state"] == "succeeded"
    assert settle(room, accept(room, "New features should include voice.", 2))["state"] == "succeeded"
    reset.assert_not_called()
    assert ask.call_count == 2


def test_code_survives_inbound_message_cleanup(isolated):
    code = "Please review if x < 0 or x > 255: return False"
    payload = {
        "type": "Create",
        "actor": {"id": "users/alice", "name": "Alice"},
        "object": {"type": "Note", "id": 42, "content": json.dumps({"message": code})},
        "target": {"id": "room"},
    }
    assert bridge.extract(payload)["message"] == code


def test_ordinary_reply_works_in_the_fixture(room):
    assert settle(room, accept(room, "Tell me about the current release"))["state"] == "succeeded"
    assert bridge.post.call_args.args[1] == "Fixture reply"


def test_legitimate_query_keeps_answer_and_room_available(room):
    reply = "Query: SELECT COUNT(*) FROM products;\nThe table contains 15 products."
    client = bridge.HermesClient.from_env.return_value
    client.run.side_effect = [HermesResult(0, json.dumps(dict(type='result', exit_code=0, text=text)))
                              for text in (reply, 'Second answer')]
    first = accept(room, "Count the products")
    second = accept(room, "Continue that", 2)
    row = settle(room, first)
    assert client.run.called, "Expected the fake model to have completed"
    assert row["state"] == "succeeded", (row["state"], row["needs_review"], row.get("error"))
    assert bridge.post.call_args_list[0].args[1] == reply
    assert settle(room, second)["state"] == "succeeded"


def test_broken_optional_memory_does_not_block_the_room(room, tmp_path, monkeypatch):
    (tmp_path / "memory.db").write_bytes(b"corrupt sqlite fixture" * 100)
    monkeypatch.setenv("TALK_LOCAL_MEMORY_CONTEXT", "1")
    first = settle(room, accept(room, "Tell me about the draft"))
    monkeypatch.setenv("TALK_MEMORY_DB_PATH", str(tmp_path / "fresh.db"))
    second = accept(room, "Continue the draft", 2)
    assert not first["needs_review"], "Local memory failed before any model execution"
    assert settle(room, second)["state"] == "succeeded"


def test_failed_reply_is_not_confirmed_conversation_history(room, monkeypatch):
    marker = "UNDISPLAYED_DRAFT_82"
    ask = Mock(side_effect=[marker, "Follow-up"])
    monkeypatch.setattr(bridge, "ask", ask)
    sync = Mock()
    monkeypatch.setattr(bridge, "sync_local_memory_message", sync)
    bridge.post.side_effect = [None, 201]
    first = settle(room, accept(room, "Draft a letter"))
    assert first["state"] == "failed"
    assert settle(room, accept(room, "Continue that", 2))["state"] == "succeeded"
    assert marker not in ask.call_args_list[1].args[2]
    assert not any(c.args[1] == "assistant" and c.args[3] == marker for c in sync.call_args_list)


def test_explicit_ocs_failure_halts_multipart_reply(isolated, monkeypatch):
    def response(ok, number):
        result = MagicMock()
        result.__enter__.return_value = result
        result.status = 200
        meta = {"status": "ok", "statuscode": 200} if ok else {"status": "failure", "statuscode": 400}
        result.read.return_value = json.dumps({"ocs": {"meta": meta, "data": {"id": number} if ok else None}}).encode()
        return result

    wire = Mock(side_effect=[response(True, 1), response(False, 2), response(True, 3)])
    monkeypatch.setattr(bridge.urllib.request, "urlopen", wire)
    monkeypatch.setattr(bridge, "ask", Mock(return_value="a" * 65000))
    rt = BridgeRuntime(bridge, env=isolated)
    try:
        row = settle(rt, accept(rt, "Write a long draft"))
        assert (wire.call_count, row["state"]) == (2, "failed")
        assert rt.queue.get_delivery("reply:" + row["id"])["state"] != "sent"
    finally:
        rt.close()


def test_jobs_includes_newest_permitted_job_after_100_others(isolated, monkeypatch):
    monkeypatch.setattr(bridge, "post", Mock(return_value=201))
    rt = BridgeRuntime(bridge, env=dict(isolated, TALK_AUTHORIZED_USERS="alice,bob"), start_workers=False)
    try:
        others = [accept(rt, "Queued request", i, "bob")["job_id"] for i in range(1, 101)]
        mine = accept(rt, "Recent request", 101)["job_id"]
        accept(rt, "/jobs", 102)
        reply = bridge.post.call_args.args[1]
        assert mine in reply
        assert not any(other in reply for other in others)
    finally:
        rt.close()


@pytest.fixture
def team(isolated, tmp_path, monkeypatch):
    config = {
        "site": isolated["NEXTCLOUD_URL"],
        "profile": "fixture",
        "grants": [{"actor": "alice", "room": "room", "project": "project"}],
        "runtime_root": str(tmp_path),
        "python_executable": sys.executable,
        "profile_home": str(tmp_path / "profile"),
        "models": ["fixture-model"],
    }
    env = dict(isolated, TALK_TEAM_MODE="1", TALK_TEAM_CONFIG=json.dumps(config), TALK_PROCESSING_REACTIONS="1")
    monkeypatch.setattr(bridge, "post", Mock(return_value=201))
    monkeypatch.setattr(bridge, "handle", Mock())
    board = Mock()
    board.create.return_value = ["demo-task"]
    board.inspect.return_value = [
        {"id": "demo-task", "status": "ready", "role": "reviewer", "prompt": "Review this", "parents": [], "result": ""}
    ]
    board.claim.return_value = {"run_id": 1}
    rt = BridgeRuntime(bridge, env=env, team_board=board, team_runner=Mock())
    try:
        yield rt
    finally:
        rt.close()


def test_old_webhook_cannot_restore_an_obsolete_preference(team):
    first = "/team instruct project @reviewer Prefer terse wording."
    newer = "Keep the technical details."
    accept(team, first, 10)
    accept(team, "/team instruct project @reviewer " + newer, 20)
    scope = team.team.config.grants[0]
    assert team.team.store.standing_instruction(scope, "reviewer") == newer
    accept(team, first, 10)
    assert team.team.store.standing_instruction(scope, "reviewer") == newer


@pytest.mark.parametrize(
    "text",
    [
        "Every Friday at 8 AM, review the latest Example Linux release.",
        "Why did my release review fail?",
    ],
)
def test_no_immediate_assignment_for_schedule_or_status(team, text):
    receipt = accept(team, text)
    if "job_id" in receipt:
        settle(team, receipt)
    team.team.board.create.assert_not_called()


def test_receipt_of_assignment_is_not_success(team):
    entered, release = threading.Event(), threading.Event()

    def slow_failure(request, cancel):
        entered.set()
        release.wait(10)
        raise RuntimeError("fixture_failure")

    team.team.runner.run.side_effect = slow_failure
    try:
        receipt = accept(team, "/team project @reviewer Check these notes.")
        assert entered.wait(5)
        settle(team, receipt)
        early_success = any(call.args[2] == "✅" for call in bridge.react.call_args_list)
    finally:
        release.set()
    wait_for(lambda: not team.team.active)
    assert not early_success, "Talk indicated success before the specialist finished"
    assert not any(call.args[2] == "✅" for call in bridge.react.call_args_list)
