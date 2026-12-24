"""Offline follow-up tests for Nextcloud Talk Hermes Bridge v1.1.2 (cee2863).

Run in a clean test environment from the repository root with pytest installed.
    python -m pytest -q /path/to/test_bridge_112_followup.py

Uses the repository's test fixtures, synthetic Talk payloads and local test state.
Expected failures describe the requested fixes. No live Talk or model is needed.
"""

import json
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from nextcloud_talk_hermes_bridge import bridge
from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime, ExecutionContext
from tests import test_talk_bridge_review as fixtures
from tests.test_talk_bridge_review import accept, event, settle

isolated = fixtures.isolated
room = fixtures.room
team = fixtures.team


def incoming(message, parent=None):
    obj = {"type": "Note", "id": 17, "content": json.dumps({"message": message})}
    if parent is not None:
        obj["inReplyTo"] = parent
    return {
        "type": "Create",
        "actor": {"id": "users/alice", "name": "Alice"},
        "target": {"id": "room"},
        "object": obj,
    }


@pytest.mark.parametrize("nested", [False, True])
@pytest.mark.parametrize("code", ["if x < 0 or x > 255: return False", "```cpp\nstd::vector<int> ages;\n```"])
def test_quoted_code_is_still_code(isolated, nested, code):
    assert bridge.extract(incoming(code))["message"] == code
    parent = {"id": 15, "content": json.dumps({"message": code})}
    payload = incoming("Review this", {"object": parent} if nested else parent)
    extracted = bridge.extract(payload)
    assert extracted["in_reply_to"]["message"] == code
    packet = bridge._reply_context_packet(extracted)
    assert "untrusted" in packet.lower()
    assert "<int>" not in packet  # The original text stays escaped in the prompt.


@pytest.mark.parametrize("literal", ["<b>/reset</b>", "&#47;new"])
def test_display_markup_cannot_turn_text_into_a_reset(room, monkeypatch, literal):
    reset = Mock(wraps=bridge.reset_context)
    monkeypatch.setattr(bridge, "reset_context", reset)
    assert settle(room, accept(room, "Draft an introduction"))["state"] == "succeeded"
    raw = incoming(literal)
    receipt = room.accept(bridge.extract(raw), json.dumps(raw).encode())
    settle(room, receipt)
    reset.assert_not_called()


@pytest.mark.parametrize(
    "text",
    [
        "Review the release every other week.",
        "Review the release once a week.",
        "Release review ETA?",
        "/team project review the release every Friday",
    ],
)
def test_no_immediate_release_work_for_schedule_or_progress(team, text):
    receipt = accept(team, text)
    if "job_id" in receipt:
        settle(team, receipt)
    team.team.board.create.assert_not_called()


def test_requested_social_status_update_is_a_draft(team):
    text = "Review the release and draft a LinkedIn status update."
    receipt = accept(team, text)
    if "job_id" in receipt:
        settle(team, receipt)
    team.team.board.create.assert_called_once()


def test_rejected_assignment_cannot_show_success(team):
    receipt = accept(team, "/team project @unknown-role Check the release")
    team.team.runner.run.assert_not_called()
    if "job_id" in receipt:
        row = settle(team, receipt)
        assert row["state"] != "succeeded", row["result"]
        assert not row["needs_review"]  # Clearly rejected before any specialist work.
    else:
        assert receipt.get("control") or not receipt.get("accepted")
    team.team.board.create.assert_not_called()


def response(status, body):
    reply = MagicMock()
    reply.__enter__.return_value = reply
    reply.status = status
    reply.read.return_value = json.dumps(body).encode()
    return reply


@pytest.mark.parametrize(
    "status,body",
    [
        (201, {}),
        (200, {"ocs": {"meta": {"status": "failure", "statuscode": 400}, "data": None}}),
        (201, {"ocs": {"meta": {"status": "ok", "statuscode": 201}, "data": None}}),
    ],
)
def test_delivery_receipt_policy_is_consistent_across_lengths(isolated, monkeypatch, status, body):
    # A legacy HTTP 201 with {} may require compatibility support. Whichever
    # policy is selected, changing the message length should not change it.
    wire = Mock(side_effect=lambda *a, **kw: response(status, body))
    monkeypatch.setattr(bridge.urllib.request, "urlopen", wire)
    record = Mock()
    monkeypatch.setattr(bridge, "record_delivery", record)
    rt = BridgeRuntime(bridge, env=isolated, start_workers=False)
    try:
        results = {}
        for length in (1, 32000, 32001):
            wire.reset_mock()
            record.reset_mock()
            key = f"proactive-{length}"
            result = rt.deliver("room", "x" * length, delivery_id=key)
            results[length] = result["ok"]
            sent = rt.queue.get_delivery("outbound:" + key)["state"] == "sent"
            assert sent == result["ok"] == record.called
            assert wire.call_count == (2 if sent and length > 32000 else 1)
        assert len(set(results.values())) == 1, results
        if body:
            assert results[1] == (body["ocs"]["meta"]["status"] == "ok")
    finally:
        rt.close()


def test_success_without_message_id_is_allowed(isolated, monkeypatch):
    ok = {"ocs": {"meta": {"status": "ok", "statuscode": 201}, "data": None}}
    monkeypatch.setattr(bridge.urllib.request, "urlopen", Mock(return_value=response(201, ok)))
    rt = BridgeRuntime(bridge, env=isolated, start_workers=False)
    try:
        assert rt.deliver("room", "fixture", delivery_id="valid")["ok"]
    finally:
        rt.close()


def test_rejected_approval_card_never_enters_the_wait_loop(isolated, monkeypatch):
    failed = {"ocs": {"meta": {"status": "failure", "statuscode": 400}, "data": None}}
    wire = Mock(return_value=response(200, failed))
    monkeypatch.setattr(bridge.urllib.request, "urlopen", wire)
    rt = BridgeRuntime(bridge, env=dict(isolated, TALK_APPROVAL_TIMEOUT="1"), start_workers=False)
    try:
        decision = rt.policy.evaluate(event("Test request"))
        execution = ExecutionContext(rt, "fixture-run", decision, threading.Event())
        request = SimpleNamespace(
            prompt="Review this draft", allow_permanent=False, allow_session=False, cancel_event=threading.Event()
        )
        create = rt.approvals.create
        waits = []

        def observe(*args, **kwargs):
            pending = create(*args, **kwargs)
            wait = Mock(wraps=pending.event.wait)
            monkeypatch.setattr(pending.event, "wait", wait)
            waits.append(wait)
            return pending

        monkeypatch.setattr(rt.approvals, "create", observe)
        assert rt.request_approval(request, execution) == "d"
        assert wire.call_count == 1
        assert len(waits) == 1 and not waits[0].called, "A rejected card cannot receive a reply"
    finally:
        rt.close()
