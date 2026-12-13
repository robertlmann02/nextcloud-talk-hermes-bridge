"""Actual installed Hermes Base contract tests (skip when Hermes is absent).

Only the external Talk client is doubled; Base/event/session classes are real.
No provider, gateway ensure, CLI process, or production connection is invoked.
"""
import asyncio

import pytest
from tests.test_native_transport import native_extra as native_extra_fixture
from tests.test_native_transport import payload, post, wait_job

pytest.importorskip('gateway.platforms.base')
from gateway.config import PlatformConfig
from gateway.platforms.base import BasePlatformAdapter

from hermes_plugins.nextcloud_talk.native_adapter import NextcloudTalkAdapter, validate_native_config
from nextcloud_talk_hermes_bridge.native_transport import extract_text

native_extra = native_extra_fixture  # pytest fixture registration


class RecordingTalkClient:
    """External network-boundary double, NOT a Hermes fallback runtime."""
    def __init__(self):
        self.posts = []
    def post(self, message, **kwargs):
        self.posts.append((message, kwargs))
        return {'message_id': 101}


def adapter_for(native_extra):
    adapter = NextcloudTalkAdapter(PlatformConfig(extra=native_extra))
    client = RecordingTalkClient()
    adapter.transport.client_factory = lambda scope: client
    return adapter, client


def test_actual_base_and_safe_event_policy(native_extra):
    adapter, _ = adapter_for(native_extra)
    assert isinstance(adapter, BasePlatformAdapter)
    assert validate_native_config(PlatformConfig(extra=native_extra))
    assert not validate_native_config(PlatformConfig(extra={}))
    raw = payload()
    raw.update(internal=True, role_authorized=True, metadata={'toolsets': ['terminal']})
    raw['object']['inReplyTo'] = {'id': 5, 'content': 'parent', 'actor': {'name': 'Parent'}}
    event = adapter.build_native_event(extract_text(raw))
    assert event.user_id == event.source.user_id == 'actor'
    assert event.source.profile == 'sandbox' and event.source.chat_id == 'room'
    assert event.reply_to_message_id == '5' and event.reply_to_text == 'parent'
    assert not event.internal and not event.source.role_authorized
    assert not event.source.delivered_via_upstream_relay
    assert event.raw_message is None and event.channel_prompt is None
    assert event.metadata == {}
    assert event.source._transport_adapter_ref() is adapter
    assert not adapter.authorization_is_upstream
    assert not adapter.supports_async_delivery and not adapter.interactive_resume
    assert adapter.toolsets_for_source(event.source) == ['web']
    event.source.profile = 'untrusted'
    with pytest.raises(PermissionError):
        adapter.toolsets_for_source(event.source)


def test_actual_base_background_completion_not_handle_return(native_extra):
    async def scenario():
        adapter, client = adapter_for(native_extra)
        started, release = asyncio.Event(), asyncio.Event()
        async def handler(event):
            started.set()
            await release.wait()
            return 'native reply'
        adapter.set_message_handler(handler)
        await adapter.connect()
        try:
            status, accepted = await asyncio.to_thread(post, adapter.transport)
            assert status == 202
            await asyncio.wait_for(started.wait(), 3)
            assert adapter.transport.runtime.queue.get(accepted['job_id'])['state'] == 'running'
            assert not client.posts
            release.set()
            row = await asyncio.to_thread(wait_job, adapter.transport, accepted['job_id'],
                                          {'succeeded', 'failed', 'interrupted'})
            assert row['state'] == 'succeeded', row
            assert client.posts == [('native reply', {'reply_to': 7, 'reference_id': client.posts[0][1]['reference_id'],
                                                      'thread_id': 0, 'thread_title': '', 'silent': False})]
            _, duplicate = await asyncio.to_thread(post, adapter.transport)
            assert duplicate['duplicate'] and len(client.posts) == 1
        finally:
            release.set()
            await adapter.disconnect()
    asyncio.run(scenario())


def test_actual_base_empty_queued_response_is_uncertain(native_extra):
    async def scenario():
        adapter, client = adapter_for(native_extra)
        async def admitted_elsewhere(event):
            return None  # Native authority can own a long-lived admitted turn.
        adapter.set_message_handler(admitted_elsewhere)
        await adapter.connect()
        try:
            _, accepted = await asyncio.to_thread(post, adapter.transport)
            row = await asyncio.to_thread(wait_job, adapter.transport, accepted['job_id'],
                                          {'failed', 'interrupted'})
            assert row['needs_review'] and row['state'] != 'succeeded'
            assert not client.posts
        finally:
            await adapter.disconnect()
    asyncio.run(scenario())


def test_actual_base_ambiguous_send_has_no_plaintext_retry(native_extra):
    async def scenario():
        adapter, client = adapter_for(native_extra)
        def ambiguous(message, **kwargs):
            client.posts.append(message)
            return {'message_id': None}
        client.post = ambiguous
        async def handler(event):
            return 'reply'
        adapter.set_message_handler(handler)
        await adapter.connect()
        try:
            _, accepted = await asyncio.to_thread(post, adapter.transport)
            row = await asyncio.to_thread(wait_job, adapter.transport, accepted['job_id'], {'failed', 'interrupted'})
            assert row['needs_review'] and len(client.posts) == 1
            delivery = adapter.transport.runtime.queue.get_delivery('native:' + accepted['job_id'] + ':1')
            assert delivery['state'] == 'ambiguous'
        finally:
            await adapter.disconnect()
    asyncio.run(scenario())


def test_cancellation_fences_without_killing_native_work(native_extra):
    async def scenario():
        adapter, client = adapter_for(native_extra)
        started, release = asyncio.Event(), asyncio.Event()
        async def handler(event):
            started.set()
            await release.wait()
            return 'late reply'
        adapter.set_message_handler(handler)
        await adapter.connect()
        try:
            _, accepted = await asyncio.to_thread(post, adapter.transport)
            await asyncio.wait_for(started.wait(), 3)
            adapter.transport.runtime.queue.cancel(accepted['job_id'], room_id='room', actor_id='actor')
            row = await asyncio.to_thread(wait_job, adapter.transport, accepted['job_id'],
                                          {'failed', 'interrupted', 'cancelled'})
            assert row['needs_review']
            assert any(not t.done() for t in adapter._background_tasks)
            release.set()
            for _ in range(100):
                if not adapter._background_tasks:
                    break
                await asyncio.sleep(0.01)
            assert not client.posts
        finally:
            release.set()
            await adapter.disconnect()
    asyncio.run(scenario())


def test_unsupported_media_is_explicit(native_extra):
    async def scenario():
        adapter, client = adapter_for(native_extra)
        result = await adapter.send_document('room', '/does-not-exist')
        assert not result.success and result.error == 'native_feature_unsupported'
        assert not client.posts
    asyncio.run(scenario())


def test_disconnect_reports_unsettled_work_without_task_kill(native_extra):
    from nextcloud_talk_hermes_bridge.runtime import ExecutionUncertain

    async def scenario():
        adapter, client = adapter_for(native_extra)
        started, release = asyncio.Event(), asyncio.Event()
        async def handler(event):
            started.set()
            await release.wait()
            return 'late response'
        adapter.set_message_handler(handler)
        await adapter.connect()
        await asyncio.to_thread(post, adapter.transport)
        await asyncio.wait_for(started.wait(), 3)
        with pytest.raises(ExecutionUncertain, match='native_disconnect_not_drained'):
            await adapter.disconnect()
        assert any(not t.done() for t in adapter._background_tasks)
        assert not client.posts
        release.set()
        for _ in range(100):
            if not adapter._background_tasks:
                break
            await asyncio.sleep(0.01)
        assert not client.posts
        await adapter.disconnect()
    asyncio.run(scenario())
