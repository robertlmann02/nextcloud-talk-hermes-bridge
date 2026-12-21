"""M1 native Talk adapter. Import lazily: Hermes is a real runtime dependency.

Only text/replies are supported. Hermes owns the engine, profiles and lifecycle;
this module never invokes a CLI, rewrites a persona, or creates a second queue.
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import re
import time
from dataclasses import dataclass, field

from gateway.config import Platform, PlatformConfig
from gateway.platforms.base import BasePlatformAdapter, SendResult
from gateway.platforms.event import MessageEvent, MessageType, ProcessingOutcome
from gateway.session import SessionSource

from nextcloud_talk_hermes_bridge.events import validate_event
from nextcloud_talk_hermes_bridge.job_queue import FinalDeliveryFailed
from nextcloud_talk_hermes_bridge.native_commands import classify_native_command
from nextcloud_talk_hermes_bridge.native_config import NativeConfig
from nextcloud_talk_hermes_bridge.native_transport import NativeTransport
from nextcloud_talk_hermes_bridge.permissions import PermissionPolicy
from nextcloud_talk_hermes_bridge.runtime import ExecutionContext, ExecutionUncertain


@dataclass
class _Settlement:
    execution: ExecutionContext
    completed: asyncio.Event = field(default_factory=asyncio.Event)
    outcome: object = None
    final_receipts: list = field(default_factory=list)
    failed: bool = False
    final_failed: bool = False
    fenced: bool = False
    inflight: int = 0
    sequence: int = 0


_SETTLEMENT: contextvars.ContextVar[_Settlement | None] = contextvars.ContextVar(
    'nextcloud_talk_native_settlement', default=None)


def validate_native_config(config) -> bool:
    """Passive operator configuration validation; no sockets, DB or environment writes."""
    try:
        NativeConfig.from_extra(config.extra)
        return True
    except (ValueError, TypeError, AttributeError):
        return False


class NextcloudTalkAdapter(BasePlatformAdapter):
    supports_async_delivery = False
    interactive_resume = False
    SUPPORTS_MESSAGE_EDITING = False
    MAX_MESSAGE_LENGTH = 32000
    _ACK_EMOJI = '👀'
    _OK_EMOJI = '✅'
    _FAIL_EMOJI = '❌'

    def __init__(self, config: PlatformConfig):
        super().__init__(config=config, platform=Platform('nextcloud_talk'))
        self.native_config = NativeConfig.from_extra(config.extra)
        self.policy = PermissionPolicy.from_env(self.native_config.env)
        self.transport = NativeTransport(self.native_config, self._dispatch_sync)
        self._native_loop = None
        self._settlements = {}
        self._dispatch_waiters = set()
        self._draining = False
        self._status_reactions = {}

    @property
    def authorization_is_upstream(self):
        return False  # Talk HMAC is not the additional gateway actor allowlist.

    def _decision(self, source: SessionSource):
        if source is None or source.platform != self.platform:
            raise PermissionError('native_source_denied')
        decision = self.policy.evaluate({'token': source.chat_id, 'actor_user_id': source.user_id})
        effective_profile = source.profile
        runner = self.gateway_runner
        if runner is not None and not getattr(runner.config, 'multiplex_profiles', False):
            # A standalone native source MUST keep profile=None. Its authenticated
            # receiving adapter/runner, not a client-supplied alias, owns that home.
            owner = getattr(self, '_owner_profile', None) or getattr(runner, '_primary_profile_name', None)
            if source.profile is not None or not owner or owner != self.policy.profile:
                raise PermissionError('native_standalone_profile_conflict')
            effective_profile = owner
        if not decision.allowed or effective_profile != decision.profile:
            raise PermissionError('native_source_policy_denied')
        self.policy.assert_native_profile_boundary(decision)
        return decision

    def toolsets_for_source(self, source):
        return list(self._decision(source).toolsets)

    def build_native_event(self, event):
        command = classify_native_command(event.get('message'))
        if not command.allowed:
            raise PermissionError(command.reason)
        room, actor = validate_event(event)
        decision = self.policy.evaluate(event)
        if not decision.allowed:
            raise PermissionError('native_event_denied')
        self.policy.assert_native_profile_boundary(decision)
        if decision.profile != self.policy.profile:
            raise PermissionError('native_profile_instance_mismatch')
        source = self.build_source(chat_id=room, chat_type='group',
                                   user_id=actor, user_name=event.get('actor_name', 'Talk user'),
                                   message_id=str(event['message_id']),
                                   thread_id=str(event['thread_id']) if event.get('thread_id') else None)
        if source.profile_route_rejected or source.profile not in (None, decision.profile):
            raise PermissionError('native_gateway_profile_conflict')
        runner = self.gateway_runner
        if runner is not None and not getattr(runner.config, 'multiplex_profiles', False):
            owner = getattr(self, '_owner_profile', None) or getattr(runner, '_primary_profile_name', None)
            if source.profile is not None or not owner or owner != decision.profile:
                raise PermissionError('native_standalone_profile_conflict')
            # Preserve build_source's canonical implicit launch-home identity.
        else:
            source.profile = decision.profile
        parent = event.get('in_reply_to') or {}
        return MessageEvent(text=event['message'], message_type=MessageType.TEXT,
                            source=source, user_id=actor, user_name=source.user_name,
                            message_id=source.message_id,
                            reply_to_message_id=str(parent['message_id']) if parent.get('message_id') else None,
                            reply_to_text=parent.get('message') or None,
                            reply_to_author_name=parent.get('actor_name') or None,
                            # No HTTP-controlled raw object, system prompt, tool grant or trust flags.
                            metadata={}, internal=False,
                            allow_gateway_control=command.allow_gateway_control)

    async def connect(self, *, is_reconnect=False):
        if self._running:
            if self._draining:
                raise ExecutionUncertain('native_disconnect_not_drained')
            return True
        if self._dispatch_waiters or any(not t.done() for t in self._background_tasks):
            raise ExecutionUncertain('native_previous_work_not_drained')
        self._native_loop = asyncio.get_running_loop()
        self._draining = False
        startup = asyncio.create_task(asyncio.to_thread(self.transport.start, start_workers=False))
        try:
            await asyncio.shield(startup)
            self.transport.start_workers()
            self._mark_connected()
        except BaseException:
            self._draining = True
            # Startup has no model workers yet; wait for a cancelled bind to finish
            # before closing, rather than leaving an orphaned listener behind.
            if not startup.done():
                try:
                    await startup
                except Exception:  # noqa: BLE001, S110 - preserve failure without logging operator data
                    pass
            await asyncio.to_thread(self.transport.close)
            self._mark_disconnected()
            raise
        return True

    async def disconnect(self):
        self._draining = True
        await asyncio.to_thread(self.transport.stop_ingress)
        # Do not call Base shutdown cancellation: protected native tools may still run.
        closed = await asyncio.to_thread(self.transport.close)
        self._mark_disconnected()
        if not closed or any(not t.done() for t in self._background_tasks):
            raise ExecutionUncertain('native_disconnect_not_drained')

    def _dispatch_sync(self, event, execution):
        loop = self._native_loop
        if loop is None or not loop.is_running() or self._draining:
            raise ExecutionUncertain('native_loop_unavailable')
        future = asyncio.run_coroutine_threadsafe(self._dispatch(event, execution), loop)
        # This worker blocks until lifecycle + actual final receipt, NOT handle_message return.
        # Never cancel this future on timeout: a tool may already have taken effect.
        try:
            return future.result()
        except concurrent.futures.CancelledError:
            raise ExecutionUncertain('native_dispatch_cancelled') from None

    async def _dispatch(self, event, execution):
        native = self.build_native_event(event)
        state = _Settlement(execution)
        self._settlements[id(native)] = state
        waiter = asyncio.current_task()
        self._dispatch_waiters.add(waiter)
        token = _SETTLEMENT.set(state)
        deadline = time.monotonic() + self.native_config.completion_timeout
        try:
            await self.handle_message(native)
            while not state.completed.is_set():
                if execution.cancellation.is_set() or time.monotonic() >= deadline:
                    state.fenced = True
                    # Finish any already-started HTTP send before queue owner can close.
                    while state.inflight:
                        await asyncio.sleep(0.02)
                    raise ExecutionUncertain('native_lifecycle_unsettled')
                await asyncio.sleep(0.02)
            if (state.outcome in (ProcessingOutcome.SUCCESS, ProcessingOutcome.FAILURE)
                    and state.final_failed and not state.failed and
                    not state.inflight and not execution.cancellation.is_set()):
                raise FinalDeliveryFailed('native_final_delivery_unconfirmed')
            if (state.outcome != ProcessingOutcome.SUCCESS or state.failed or
                    not state.final_receipts or execution.cancellation.is_set()):
                raise ExecutionUncertain('native_completion_without_final_receipt')
            return {'message_ids': tuple(state.final_receipts)}
        except asyncio.CancelledError:
            raise ExecutionUncertain('native_wait_cancelled') from None
        finally:
            state.fenced = True
            _SETTLEMENT.reset(token)
            self._settlements.pop(id(native), None)
            self._dispatch_waiters.discard(waiter)

    def _reactions_enabled(self):
        return self.native_config.env.get('TALK_NATIVE_REACTIONS', '0') == '1'

    async def _add_reaction(self, chat_id, message_id, emoji):
        if not self._reactions_enabled() or self._draining:
            return
        if len(self._status_reactions) >= 1024:
            return
        await asyncio.to_thread(self.transport.set_reaction, chat_id, message_id, emoji)
        self._status_reactions[(chat_id, message_id)] = emoji

    async def _remove_reaction(self, chat_id, message_id):
        key = (chat_id, message_id)
        emoji = self._status_reactions.get(key)
        if emoji is not None:
            await asyncio.to_thread(self.transport.set_reaction, chat_id, message_id, emoji, remove=True)
            self._status_reactions.pop(key, None)

    async def on_processing_start(self, event):
        self._decision(event.source)
        if self._reactions_enabled() and event.message_id:
            await self._add_reaction(event.source.chat_id, event.message_id, self._ACK_EMOJI)

    async def on_processing_complete(self, event, outcome):
        state = self._settlements.get(id(event))
        if state is not None:
            state.fenced = True
            state.outcome = outcome
            state.completed.set()
        try:
            await super().on_processing_complete(event, outcome)
        finally:
            self._status_reactions.pop((event.source.chat_id, event.message_id), None)

    async def send_final_ledgered(self, event, session_key, text_content, metadata, *,
                                  reply_to, is_ephemeral_response=False):
        # Own this final exclusively in the Talk ledger. The generic gateway
        # ledger can redeliver failed rows on startup, unsafe after a lost POST.
        state = _SETTLEMENT.get()
        if state is None or state is not self._settlements.get(id(event)) or state.final_failed:
            raise ExecutionUncertain('native_final_scope_missing')
        result = await self._send_text(event.source.chat_id, text_content, reply_to,
                                       dict(metadata or {}, notify=True), settled_final=True)
        if not result.success and result.error == 'native_delivery_uncertain':
            # This specific hook runs after handler return. A failed lifecycle
            # with no such proof (timeout, handler error, empty result) fences.
            state.final_failed = True
        return result, self

    def _send_retry_is_final(self, result):
        # All native failures are terminal: plain-text fallback is also a second POST.
        return not result.success

    async def send(self, chat_id, content, reply_to=None, metadata=None):
        return await self._send_text(chat_id, content, reply_to, metadata, settled_final=False)

    async def _send_text(self, chat_id, content, reply_to, metadata, *, settled_final):
        state = _SETTLEMENT.get()
        if self._draining or not self._running or state is not None and (state.fenced or state.final_failed):
            return SendResult(success=False, error='native_delivery_fenced', retryable=False)
        if reply_to is not None and (not isinstance(reply_to, str) or
                                    not re.fullmatch(r'[1-9][0-9]{0,19}', reply_to)):
            if state:
                state.failed = True
            return SendResult(success=False, error='native_reply_invalid', retryable=False)
        if metadata is not None and not isinstance(metadata, dict):
            if state:
                state.failed = True
            return SendResult(success=False, error='native_metadata_invalid', retryable=False)
        if metadata and metadata.get('media_files'):
            if state:
                state.failed = True
            return SendResult(success=False, error='native_feature_unsupported', retryable=False)
        metadata = metadata or {}
        thread_id = metadata.get('thread_id', 0)
        if thread_id is None:
            thread_id = 0
        if isinstance(thread_id, str) and re.fullmatch(r'[1-9][0-9]{0,18}', thread_id):
            thread_id = int(thread_id)
        title = metadata.get('thread_title', metadata.get('threadTitle', ''))
        if state:
            state.sequence += 1
            state.inflight += 1
        try:
            receipt = await asyncio.to_thread(
                self.transport.send_text, chat_id, content, reply_to=int(reply_to or 0),
                thread_id=thread_id, thread_title=title, silent=metadata.get('silent', False),
                delivery_id=(state.execution.job_id + ':' + str(state.sequence)) if state else None,
                execution=state.execution if state else None)
            if state and (metadata or {}).get('notify') is True:
                state.final_receipts.append(receipt['message_id'])
            return SendResult(success=True, message_id=receipt['message_id'])
        except Exception:  # noqa: BLE001 - no transport exception permits replay
            if state and not settled_final:
                state.failed = True
            return SendResult(success=False, error='native_delivery_uncertain', retryable=False)
        finally:
            if state:
                state.inflight -= 1

    async def send_typing(self, chat_id, metadata=None):
        return None  # No Talk typing protocol in M1.

    async def get_chat_info(self, chat_id):
        if chat_id not in self.policy.rooms or chat_id in self.policy.denied_rooms:
            raise PermissionError('native_outbound_room_denied')
        return {'id': chat_id, 'name': 'Nextcloud Talk', 'type': 'group'}

    async def _unsupported(self, *args, **kwargs):
        state = _SETTLEMENT.get()
        if state:
            state.failed = True
        return SendResult(success=False, error='native_feature_unsupported', retryable=False)

    async def delete_message(self, *args, **kwargs):
        await self._unsupported(*args, **kwargs)
        return False

    async def send_slash_confirm(self, *args, **kwargs):
        # Definite absence of inline buttons, not an ambiguous attempted send.
        # Hermes retains its own authenticated confirmation rules/text fallback.
        return SendResult(success=False, error='native_inline_confirmation_unsupported', retryable=False)

    edit_message = send_image = send_image_file = _unsupported
    send_document = send_audio = send_voice = send_video = send_animation = _unsupported
    send_draft = send_multiple_images = send_private_notice = _unsupported
    send_exec_approval = send_clarify = _unsupported
