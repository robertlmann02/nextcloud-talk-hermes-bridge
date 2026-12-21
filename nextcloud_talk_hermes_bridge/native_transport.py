"""Authenticated bounded native ingress, sharing the existing BridgeRuntime queue.

No CLI launch, persona rewriting, secondary work queue, or global bridge settings.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler

from .artifacts import Scope
from .events import parse_json_body, stable_actor, validate_event
from .job_queue import StateConflict, create_worker_pool
from .native_commands import classify_native_command
from .native_config import NativeConfig
from .permissions import PermissionPolicy
from .runtime import BridgeRuntime, ExecutionUncertain, current_execution, send_parts
from .security import RateLimiter, SecurityError, validated_content_length, verify_talk_hmac
from .server import BoundedHTTPServer
from .talk_client import PrivateTalkClient, TALK_MESSAGE_LIMIT, TransportError


def ignored_notification(payload, policy):
    """Acknowledge signed bot lifecycle/self events without running an agent."""
    actor = payload.get('actor') or {}
    obj = payload.get('object') or {}
    target = payload.get('target') or {}
    if not all(isinstance(value, dict) for value in (actor, obj, target)):
        return False
    if not isinstance(actor.get('id'), str) or not actor['id'].startswith('bots/'):
        return False
    if payload.get('type') in ('Join', 'Leave') and obj.get('type') == 'Collection':
        room = obj.get('id')
    elif payload.get('type') == 'Create' and obj.get('type') == 'Note':
        room = target.get('id')
    else:
        return False
    if (not isinstance(room, str) or room not in policy.rooms or room in policy.denied_rooms
            or policy.routes.get(room, {}).get('deny')):
        raise PermissionError('native_notification_room_denied')
    return True


def extract_text(payload):
    """M1 accepts text/replies only; media/protocol events have no native path yet."""
    if payload.get('type') != 'Create':
        raise SecurityError('native_event_unsupported')
    obj = payload.get('object')
    if not isinstance(obj, dict) or obj.get('type') not in (None, 'Note'):
        raise SecurityError('native_event_unsupported')
    content = obj.get('content')
    if not isinstance(content, str):
        raise SecurityError('native_text_required')
    if content.lstrip().startswith('{'):
        body = parse_json_body(content.encode())
        params = body.get('parameters') or body.get('messageParameters') or {}
        entries = params.values() if isinstance(params, dict) else params if isinstance(params, list) else []
        if (body.get('message') in ('file_shared', '{file}') or
                any(isinstance(v, dict) and v.get('type') == 'file' for v in entries) or
                isinstance(params, dict) and any(k in params for k in ('file', 'metaData', 'metadata'))):
            raise SecurityError('native_media_unsupported')
    # Safe normalization only. Never call bridge.handle/ask or enrich media.
    from .bridge import extract
    event = extract(payload, enrich_media=False)
    if event is None:
        raise SecurityError('native_event_unsupported')
    validate_event(event)
    command = classify_native_command(event['message'])
    if not command.allowed:
        # Protected approval/stop controls require a separate authenticated
        # priority lane; never let legacy shortcuts or the model consume them.
        raise SecurityError(command.reason)
    return event


class NativeGatewayBridge:
    """Synchronous BridgeRuntime facade; dispatch waits for native settlement."""
    APP_ID = 'nextcloud_talk_native'

    def __init__(self, transport, dispatch):
        self.transport, self.dispatch = transport, dispatch
        self.HERMES_PROFILE = transport.config.env['HERMES_PROFILE']

    @staticmethod
    def extract(payload):
        return extract_text(payload)

    def handle(self, event):
        execution = current_execution()
        if execution is None:
            raise ExecutionUncertain('native_execution_context_missing')
        return self.dispatch(event, execution)

    def post(self, room, message, reply_to=0, **kwargs):
        receipt = self.transport.send_text(room, message, reply_to=reply_to)
        if isinstance(kwargs.get('_message_result'), dict):
            kwargs['_message_result'].update(receipt)
        return 201

    def deliver(self, room, message, **kwargs):
        receipt = self.transport.send_text(room, message, reply_to=kwargs.get('reply_to', 0))
        return dict(receipt, ok=True)


class NativeTransport:
    def __init__(self, config: NativeConfig, dispatch, *, client_factory=None):
        self.config = config
        self.policy = PermissionPolicy.from_env(config.env)
        self.bridge = NativeGatewayBridge(self, dispatch)
        self.runtime = None
        self.server = None
        self.thread = None
        self.accepting = False
        self.client_factory = client_factory or self._client
        # Validate trusted endpoint/credentials before accepting any work.
        self._client(Scope('native', next(iter(self.policy.rooms)), config.owner_username, 'config'))

    def _client(self, scope):
        return PrivateTalkClient(self.config.base_url, scope,
                                 owner_username=self.config.owner_username,
                                 owner_password=self.config.owner_password,
                                 bot_secret=self.config.bot_secret,
                                 allow_loopback_http=self.config.allow_loopback_http)

    @property
    def address(self):
        return self.server.server_address if self.server else None

    def start(self, *, start_workers=True):
        if self.runtime is not None:
            raise RuntimeError('native_transport_already_started')
        self.runtime = BridgeRuntime(self.bridge, env=dict(self.config.env), start_workers=False)
        settings = self.runtime.settings
        limiter = RateLimiter(settings.rate_limit_per_minute, settings.rate_limit_per_minute / 60)
        transport = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass  # no message, actor, secret, or endpoint logs

            def respond(self, status, data):
                body = json.dumps(data, separators=(',', ':')).encode()
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                self.wfile.write(body)

            def do_POST(self):
                if self.path != '/hook':
                    return self.respond(404, {'error': 'not_found'})
                if not transport.accepting:
                    return self.respond(503, {'error': 'native_draining'})
                if not limiter.allow(self.client_address[0]):
                    return self.respond(429, {'error': 'rate_limited'})
                try:
                    length = validated_content_length(self.headers, settings.max_request_bytes)
                    raw = self.rfile.read(length)
                    self.server.mark_body_received(self.connection)
                    if len(raw) != length:
                        raise SecurityError('incomplete_body')
                    if not verify_talk_hmac(self.headers, raw, transport.config.bot_secret):
                        return self.respond(401, {'error': 'authentication_required'})
                    payload = parse_json_body(raw, max_bytes=settings.max_request_bytes)
                    if ignored_notification(payload, transport.policy):
                        return self.respond(200, {'ignored': True})
                    event = extract_text(payload)
                    identity = json.dumps([event['token'], stable_actor(event)], separators=(',', ':'))
                    if not limiter.allow('actor:' + hashlib.sha256(identity.encode()).hexdigest()):
                        return self.respond(429, {'error': 'rate_limited'})
                    runtime = transport.runtime
                    if runtime is None:
                        return self.respond(503, {'error': 'native_draining'})
                    result = runtime.accept(event, raw, strict_payload=True)
                    return self.respond(202, result)
                except StateConflict:
                    return self.respond(409, {'error': 'event_identity_conflict'})
                except SecurityError:
                    return self.respond(400, {'error': 'invalid_or_unsupported_event'})
                except PermissionError:
                    return self.respond(403, {'error': 'event_not_authorized'})
                except Exception:  # noqa: BLE001 - admission boundary returns no internals
                    return self.respond(503, {'error': 'native_admission_unavailable'})

        try:
            self.server = BoundedHTTPServer((self.config.listen_host, self.config.listen_port), Handler,
                                            max_connections=settings.max_http_connections,
                                            read_timeout=settings.socket_timeout_seconds)
            self.accepting = True
            self.thread = threading.Thread(target=self.server.serve_forever,
                                           kwargs={'poll_interval': 0.05}, daemon=True,
                                           name='talk-native-ingress')
            self.thread.start()
            if start_workers:
                self.start_workers()
        except BaseException:
            self.stop_ingress()
            if self.runtime.close(timeout=self.config.drain_timeout):
                self.runtime = None
            raise

    def start_workers(self):
        runtime = self.runtime
        if runtime is None or runtime.pool is not None:
            raise RuntimeError('native_worker_start_invalid')
        runtime.pool = create_worker_pool(
            runtime.queue, runtime._execute,
            workers=min(runtime.settings.workers, runtime.settings.max_concurrent_jobs))

    def stop_ingress(self):
        self.accepting = False
        if self.server:
            if self.thread and self.thread.is_alive():
                self.server.shutdown()
            self.server.server_close()
            if self.thread:
                self.thread.join(timeout=self.config.drain_timeout)
            self.server = self.thread = None

    def close(self):
        self.stop_ingress()
        if self.runtime is not None:
            if not self.runtime.close(timeout=self.config.drain_timeout):
                return False
            self.runtime = None
        return True

    def set_reaction(self, room, message_id, reaction, *, remove=False):
        if (not isinstance(room, str) or room not in self.policy.rooms or
                room in self.policy.denied_rooms or self.policy.routes.get(room, {}).get('deny')):
            raise PermissionError('native_outbound_room_denied')
        if self.runtime is None:
            raise ExecutionUncertain('native_runtime_closed')
        scope = Scope('native', room, self.config.owner_username, 'reaction')
        return self.client_factory(scope).set_reaction(message_id, reaction, remove=remove)

    def send_text(self, room, message, *, reply_to=0, delivery_id=None, execution=None,
                  thread_id=0, thread_title='', silent=False):
        if (not isinstance(room, str) or room not in self.policy.rooms or
                room in self.policy.denied_rooms or self.policy.routes.get(room, {}).get('deny')):
            raise PermissionError('native_outbound_room_denied')
        if not isinstance(message, str) or not message.strip():
            raise ValueError('native_outbound_text_invalid')
        if type(reply_to) is not int or reply_to < 0:
            raise ValueError('native_reply_invalid')
        if (type(thread_id) is not int or thread_id < 0 or type(silent) is not bool or
                not isinstance(thread_title, str) or len(thread_title) > 200):
            raise ValueError('native_thread_fields_invalid')
        if execution is not None and (execution.runtime is not self.runtime or
                                     execution.decision.room_id != room or
                                     execution.cancellation.is_set()):
            raise ExecutionUncertain('native_delivery_scope_cancelled')
        runtime = self.runtime
        if runtime is None:
            raise ExecutionUncertain('native_runtime_closed')
        if len(message) > max(TALK_MESSAGE_LIMIT, runtime.settings.output_max_chars):
            raise ValueError('native_outbound_text_invalid')
        key = 'native:' + (delivery_id or uuid.uuid4().hex)
        descriptor = {'room': room, 'message': message, 'reply_to': reply_to,
                      'thread_id': thread_id, 'thread_title': thread_title, 'silent': silent}
        reservation = runtime.queue.reserve_delivery(key, descriptor,
                                                     job_id=execution.job_id if execution else None)
        if not reservation['created']:
            raise ExecutionUncertain('native_delivery_already_reserved')
        actor = execution.decision.actor_id if execution else 'native'
        scope = Scope(actor, room, self.config.owner_username, execution.job_id if execution else key)

        def send(part, reference):
            if execution and execution.cancellation.is_set():
                raise ExecutionUncertain('native_delivery_scope_cancelled')
            try:
                receipt = client.post(part, reply_to=reply_to, reference_id=reference,
                                      thread_id=thread_id, thread_title=thread_title, silent=silent)
            except TransportError as error:
                if (str(error) not in {'post_receipt_unconfirmed', 'transport_unconfirmed'} or
                        not callable(getattr(client, 'resolve_post_receipt', None))):
                    raise
                # Some Talk servers return data:null after accepting the POST.
                # Only read back this exact reference. Never perform a second POST.
                receipt = client.resolve_post_receipt(reference, part)
            mid = receipt.get('message_id') if isinstance(receipt, dict) else None
            if type(mid) not in (str, int) or not re.fullmatch(r'[1-9][0-9]{0,18}', str(mid)):
                raise ExecutionUncertain('native_delivery_receipt_missing')
            return {'message_id': str(mid), 'ok': True}

        try:
            client = self.client_factory(scope)
            result = send_parts(message, key, send, ledger=runtime.queue,
                                job_id=execution.job_id if execution else None,
                                reference_id=hashlib.sha256(key.encode()).hexdigest())
            runtime.queue.mark_delivery_sent(key, remote_id=result['message_id'])
            return {'message_id': result['message_id']}
        except Exception:  # noqa: BLE001 - a missing receipt is always ambiguous
            runtime.queue.mark_delivery_ambiguous(key)
            raise ExecutionUncertain('native_delivery_uncertain') from None
