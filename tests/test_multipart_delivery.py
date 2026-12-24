"""Long text through the public transports and the real SQLite worker."""
import asyncio
import json
import time
from unittest.mock import Mock

import pytest

from nextcloud_talk_hermes_bridge.job_queue import StateConflict
from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime, ExecutionUncertain
from tests.test_runtime_integration_v2 import event
from tests.test_native_transport import native_extra as native_extra_fixture

native_extra = native_extra_fixture
TEXT = 'prefix' + '🍀' * 31993 + ' \n\n  ' + 'ab' * 17000 + 'suffix'
ROOM = 'fixture-room'


@pytest.mark.parametrize('invalid', [{'ok': 'false'}, {'ok': 1}, {'ok': True, 'post_status': 503},
                                    {'ok': True, 'unconfirmed': True}, {'ok': True, 'post_status': None}])
def test_uncertain_adapter_receipt_stops_parts(invalid):
    from nextcloud_talk_hermes_bridge.runtime import send_parts
    send = Mock(return_value=invalid)
    with pytest.raises(ExecutionUncertain):
        send_parts(TEXT, 'test', send)
    assert send.call_count == 1


@pytest.fixture
def bridge(monkeypatch):
    from nextcloud_talk_hermes_bridge import bridge
    for name in ('append_turn', 'sync_local_memory_message', 'acknowledge_received', 'log'):
        monkeypatch.setattr(bridge, name, Mock())
    monkeypatch.setattr(bridge, 'build_context_packet', Mock(return_value=''))
    return bridge


@pytest.fixture
def env(tmp_path):
    return dict(TALK_BRIDGE_STATE_DIR=str(tmp_path), TALK_POLICY_MODE='secure',
                TALK_ALLOWED_ROOMS=ROOM, TALK_AUTHORIZED_USERS='alice',
                HERMES_PROFILE='fixture', HERMES_TOOLSETS='web', TALK_WORKERS='1')


def receipts(runtime):
    with runtime.queue.db.transaction() as db:
        return [dict(row) for row in db.execute('SELECT * FROM deliveries ORDER BY rowid')]


def wait(runtime, job):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        row = runtime.queue.get(job['job_id'])
        if row['state'] in ('failed', 'succeeded'):
            return row
        time.sleep(.01)
    pytest.fail('worker did not settle')


def test_clean_preserves_long_formatted_answer(bridge):
    assert bridge.clean(TEXT) == TEXT


@pytest.mark.parametrize('size', [6001, 31999, 32000, 32001, len(TEXT)])
def test_proactive_exact_parts_once(bridge, monkeypatch, env, size):
    posts = []
    def post(token, part, reply_to, **fields):
        assert token == ROOM and reply_to == 4 and fields['silent'] and fields['thread_id'] == 9
        posts.append((part, fields['reference_id']))
        if '_message_result' in fields:
            fields['_message_result']['message_id'] = len(posts)
        return 201
    monkeypatch.setattr(bridge, 'post', post)
    opts = dict(delivery_id='scheduled', reply_to=4, silent=True, thread_id=9, reference_id='stable')
    text = TEXT[:size]
    runtime = BridgeRuntime(bridge, env=env, start_workers=False)
    try:
        assert runtime.deliver(ROOM, text, **opts)['ok']
        assert runtime.deliver(ROOM, text, **opts)['duplicate']
        with pytest.raises(StateConflict):
            runtime.deliver(ROOM, text + 'x', **opts)
        assert [len(part) for part, _ in posts] == [len(text[i:i+32000]) for i in range(0, size, 32000)]
        assert ''.join(part for part, _ in posts) == text
        assert len(set(ref for _, ref in posts)) == len(posts)
        assert bridge.append_turn.call_count == bridge.sync_local_memory_message.call_count == 1
        assert bridge.append_turn.call_args.args[3] == text
        if size > 32000:
            assert [row['remote_id'] for row in receipts(runtime)[1:]] == [str(i+1) for i in range(len(posts))]
    finally:
        runtime.close()


def test_reactive_ambiguity_quarantines_not_room(bridge, monkeypatch, env):
    ask = Mock(side_effect=[TEXT, 'next'])
    monkeypatch.setattr(bridge, 'ask', ask)
    post = Mock(side_effect=[201, TimeoutError(), 201])
    monkeypatch.setattr(bridge, 'post', post)
    runtime = BridgeRuntime(bridge, env=env)
    try:
        first = runtime.accept(event(), b'1')
        second = runtime.accept(event(message_id=2), b'2')
        assert wait(runtime, first)['state'] == 'failed'
        assert wait(runtime, second)['state'] == 'succeeded'
        assert runtime.accept(event(), b'1')['duplicate']
        assert ask.call_count == 2
        assert [c.args[1] for c in post.call_args_list] == [TEXT[:32000], TEXT[32000:64000], 'next']
        assert [d['state'] for d in receipts(runtime)] == ['ambiguous', 'sent', 'ambiguous', 'sent']
    finally:
        runtime.close()


def test_native_multipart_readback(native_extra):
    from nextcloud_talk_hermes_bridge.native_config import NativeConfig
    from nextcloud_talk_hermes_bridge.native_transport import NativeTransport
    from nextcloud_talk_hermes_bridge.talk_client import TransportError
    client = Mock()
    client.post.side_effect = [{'message_id': 11}, TransportError('transport_unconfirmed'), {'message_id': 13}]
    client.resolve_post_receipt.return_value = {'message_id': 12}
    transport = NativeTransport(NativeConfig.from_extra(native_extra), lambda *args: None,
                                client_factory=lambda scope: client)
    transport.start()
    try:
        result = transport.send_text('room', TEXT, delivery_id='job', thread_id=7, silent=True)
        assert result['message_id'] == '13'
        calls = client.post.call_args_list
        assert ''.join(c.args[0] for c in calls) == TEXT
        assert all(c.kwargs['thread_id'] == 7 and c.kwargs['silent'] for c in calls)
        assert len({c.kwargs['reference_id'] for c in calls}) == 3
        client.resolve_post_receipt.assert_called_once_with(calls[1].kwargs['reference_id'], TEXT[32000:64000])
        assert [d['remote_id'] for d in receipts(transport.runtime)[1:]] == ['11', '12', '13']
        with pytest.raises(ExecutionUncertain):
            transport.send_text('room', TEXT, delivery_id='job', thread_id=7, silent=True)
        assert client.post.call_count == 3
    finally:
        transport.close()


def test_cron_forwards_complete_logical_message(monkeypatch):
    from tests.test_hermes_cron_plugin import load_adapter, _FakeResponse
    adapter = load_adapter()
    monkeypatch.setenv('NEXTCLOUD_TALK_DELIVER_URL', 'http://localhost/deliver')
    monkeypatch.setenv('NEXTCLOUD_TALK_DELIVER_SECRET', 'test-secret')
    wire = Mock(return_value=_FakeResponse())
    monkeypatch.setattr(adapter.urllib.request, 'urlopen', wire)
    assert asyncio.run(adapter._standalone_send(None, ROOM, TEXT))['success']
    assert wire.call_count == 1 and json.loads(wire.call_args.args[0].data)['message'] == TEXT


def test_native_final_only_failure_releases_room(native_extra):
    pytest.importorskip('gateway.platforms.base')
    from tests.test_native_adapter import adapter_for, post, payload, wait_job

    async def scenario():
        native_extra['native']['TALK_NATIVE_COMPLETION_TIMEOUT'] = '10'
        adapter, client = adapter_for(native_extra)
        calls = []
        async def reply(event):
            calls.append(event.message_id)
            return TEXT if len(calls) == 1 else 'later'
        adapter.set_message_handler(reply)
        client.post = Mock(side_effect=[{'message_id': 10}, TimeoutError(), {'message_id': 12}])
        await adapter.connect()
        try:
            _, initial = await asyncio.to_thread(post, adapter.transport)
            first = await asyncio.to_thread(wait_job, adapter.transport, initial['job_id'], {'failed'})
            assert first['error'] == 'final_delivery_unconfirmed'
            _, later = await asyncio.to_thread(post, adapter.transport, payload(8))
            await asyncio.to_thread(wait_job, adapter.transport, later['job_id'], {'succeeded'})
            assert len(calls) == 2 and client.post.call_count == 3
        finally:
            await adapter.disconnect()
    asyncio.run(scenario())


def test_proactive_ambiguous_restart_no_replay(bridge, env, monkeypatch):
    post = Mock(side_effect=[201, None])
    monkeypatch.setattr(bridge, 'post', post)
    for attempt in range(2):
        runtime = BridgeRuntime(bridge, env=env, start_workers=False)
        try:
            result = runtime.deliver(ROOM, TEXT, delivery_id='report')
            assert not result['ok']
            if attempt:
                assert result['duplicate'] and result['status'] == 'ambiguous'
            assert [d['state'] for d in receipts(runtime)] == ['ambiguous', 'sent', 'ambiguous']
            assert post.call_count == 2
            bridge.append_turn.assert_not_called()
        finally:
            runtime.close()


def test_execution_uncertainty_still_fences(bridge, env, monkeypatch):
    ask = Mock(side_effect=ExecutionUncertain('final_delivery_unconfirmed'))
    monkeypatch.setattr(bridge, 'ask', ask)
    runtime = BridgeRuntime(bridge, env=env)
    try:
        first = runtime.accept(event(), b'1')
        assert wait(runtime, first)['needs_review']
    finally:
        runtime.close()
    runtime = BridgeRuntime(bridge, env=env, start_workers=False)
    try:
        runtime.accept(event(message_id=2), b'2')
        assert runtime.queue.claim('other') is None
        assert not receipts(runtime)
    finally:
        runtime.close()


def test_signed_unicode_parts_stable_and_receipted(bridge, env, monkeypatch, tmp_path):
    import hashlib
    import hmac
    import urllib.parse
    from tests.test_reference_id_v2 import ReferenceIdTests
    monkeypatch.setattr(bridge, 'talk_bot_secret', lambda: 'secret')
    refs = []
    def wire(request, timeout):
        fields = urllib.parse.parse_qs(request.data.decode())
        message = fields['message'][0]
        nonce = request.get_header('X-nextcloud-talk-bot-random')
        signature = hmac.new(b'secret', (nonce + message).encode(), hashlib.sha256).hexdigest()
        assert signature == request.get_header('X-nextcloud-talk-bot-signature')
        refs.append(fields['referenceId'][0])
        return ReferenceIdTests.response({'id': len(refs), 'message': message})
    monkeypatch.setattr(bridge.urllib.request, 'urlopen', wire)
    for i in (0, 1):
        env['TALK_BRIDGE_STATE_DIR'] = str(tmp_path / str(i))
        runtime = BridgeRuntime(bridge, env=env, start_workers=False)
        try:
            assert runtime.deliver(ROOM, TEXT, reference_id='report')['ok']
            assert all(d['remote_id'] for d in receipts(runtime)[1:])
        finally:
            runtime.close()
    assert refs[:3] == refs[3:] and len(set(refs)) == 3


def test_signed_hook_large_subprocess_answer_is_one_logical_delivery():
    from tests.test_final_security_contract import FinalSecurityContractTests
    case = FinalSecurityContractTests()
    try:
        case.setUp()
        status, accepted = case.request()
        assert status == 202
        assert case.wait_job(accepted['job_id'])['state'] == 'succeeded'
        parts = []
        while not case.sent.empty():
            room, part = case.sent.get_nowait()
            assert room == ROOM and 0 < len(part) <= 32000
            parts.append(part)
        assert len(parts) > 1
        answer = ''.join(parts)
        assert answer.startswith('oooo') and answer.endswith('FIXTURE_FINAL_RESULT')
        assert len(answer) <= case.runtime.settings.output_max_chars
        rows = receipts(case.runtime)
        assert len(rows) == len(parts) + 1
        assert all(row['state'] == 'sent' and row['job_id'] == accepted['job_id'] for row in rows)
        assert case.request()[1]['duplicate'] and case.sent.empty()
    finally:
        case.doCleanups()


def test_direct_bot_post_never_sends_oversized_payload(bridge, monkeypatch):
    import urllib.parse
    from tests.test_reference_id_v2 import ReferenceIdTests
    monkeypatch.setattr(bridge, 'talk_bot_secret', lambda: 'secret')
    wire = Mock(side_effect=[ReferenceIdTests.response({'id': 1}), TimeoutError()])
    monkeypatch.setattr(bridge.urllib.request, 'urlopen', wire)
    receipt = {}
    assert bridge.post(ROOM, TEXT, reply_to=9, reference_id='fixture', _message_result=receipt) is None
    posted = [urllib.parse.parse_qs(c.args[0].data.decode()) for c in wire.call_args_list]
    assert [fields['message'][0] for fields in posted] == [TEXT[:32000], TEXT[32000:64000]]
    assert all(fields['replyTo'] == ['9'] for fields in posted)
    assert len({fields['referenceId'][0] for fields in posted}) == 2
    assert not receipt
