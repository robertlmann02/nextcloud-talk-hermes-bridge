"""Controlled caller-path QA, not live Nextcloud/Hermes provider proof.

Keep real HTTP parsing, extraction, policy, queue, handle/ask and subprocess
transport. Only external posting, optional context providers and the Hermes
executable are replaced with local fixtures.
"""
import base64
import contextlib
import hashlib
import hmac
import http.client
import importlib
import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime
from nextcloud_talk_hermes_bridge.security import RateLimiter
from nextcloud_talk_hermes_bridge.server import BoundedHTTPServer


class FinalSecurityContractTests(unittest.TestCase):
    def setUp(self):
        self.b = importlib.import_module('nextcloud_talk_hermes_bridge.bridge')
        self.import_defaults = (self.b.ENABLE_YOLO, self.b.ACCEPT_HOOKS, self.b.TOOLSETS, self.b.APPROVAL_PROMPTS)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix='final-security-')))
        self.env = dict(os.environ)
        self.env.update(TALK_BRIDGE_STATE_DIR=str(self.root), TALK_ALLOWED_ROOMS='fixture-room',
                        TALK_AUTHORIZED_USERS='alice', HERMES_PROFILE='fixture',
                        TALK_WORKERS='1', TALK_MAX_CONCURRENT_JOBS='1',
                        TALK_MAX_REQUEST_BYTES='1024', APP_SECRET='fixture-lifecycle-secret',
                        TALK_ADMIN_SECRET='fixture-admin-secret')
        for key in ('HERMES_TOOLSETS', 'TALK_POLICY_ROUTES', 'TALK_POLICY_USERS',
                    'TALK_ALLOW_SHARED_NATIVE_PROFILE', 'TALK_POLICY_MODE', 'TALK_LOG_CONVERSATIONS',
                    'HERMES_YOLO', 'HERMES_ACCEPT_HOOKS', 'TALK_APPROVAL_PROMPTS'):
            self.env.pop(key, None)
        self.stack.enter_context(mock.patch.dict(os.environ, self.env, clear=True))
        self.capture = self.root / 'launch.json'
        script = self.root / 'fixture_cli.py'
        script.write_text('''import json,os,pathlib,sys,threading
p=pathlib.Path(sys.argv[sys.argv.index('--query-file')+1])
pathlib.Path(%r).write_text(json.dumps({'argv':sys.argv[1:],'mode':p.stat().st_mode & 0o777,'prompt':p.read_text(),'yolo':os.getenv('HERMES_YOLO_MODE')}))
def emit(fd, char):
 for _ in range(160): os.write(fd,char*8192)
t=threading.Thread(target=emit,args=(2,b'e'));t.start()
assert sys.argv[sys.argv.index('--format')+1]=='stream-json'
for _ in range(160): print(json.dumps(dict(type='tool',text='x'*8192)))
t.join();print(json.dumps(dict(type='result',exit_code=0,text='o'*64000+'FIXTURE_FINAL_RESULT')),flush=True)
''' % str(self.capture), encoding='utf-8')
        self.stack.enter_context(mock.patch.object(self.b, 'HERMES', [sys.executable, str(script)]))
        self.stack.enter_context(mock.patch.object(self.b, 'HERMES_PROFILE', 'fixture'))
        self.stack.enter_context(mock.patch.object(self.b, 'HERMES_HOME_DIR', str(self.root)))
        self.stack.enter_context(mock.patch.object(self.b, 'ENABLE_YOLO', False))
        self.stack.enter_context(mock.patch.object(self.b, 'ACCEPT_HOOKS', False))
        self.stack.enter_context(mock.patch.object(self.b, 'APPROVAL_PROMPTS', True))
        self.stack.enter_context(mock.patch.object(self.b, 'talk_bot_secret', return_value='fixture-hook-secret'))
        self.sent = queue.Queue()
        def post(room, message, *args, **kwargs):
            self.sent.put((room, message))
            return 201
        self.stack.enter_context(mock.patch.object(self.b, 'post', side_effect=post))
        for name in ('acknowledge_received', 'append_turn', 'sync_local_memory_message'):
            self.stack.enter_context(mock.patch.object(self.b, name))
        for name in ('build_context_packet', 'build_nextcloud_ai_context'):
            self.stack.enter_context(mock.patch.object(self.b, name, return_value=''))
        self.stack.enter_context(mock.patch.object(self.b, '_METADATA_LOGGER', None))
        self.stack.enter_context(mock.patch.object(self.b, '_CONTENT_LOGGER', None))
        self.execution_errors = []
        original_handle = self.b.handle
        def handle(event):
            try:
                return original_handle(event)
            except Exception as exc:
                self.execution_errors.append(type(exc).__name__ + ': ' + str(exc))
                raise
        self.stack.enter_context(mock.patch.object(self.b, 'handle', side_effect=handle))
        self.runtime = BridgeRuntime(self.b, env=self.env)
        self.server = BoundedHTTPServer(('127.0.0.1', 0), self.b.Handler, max_connections=2, read_timeout=2)
        self.server.runtime = self.runtime
        self.server.rate_limiter = RateLimiter(100, 1)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02})
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.assertTrue(self.runtime.close(timeout=5))
        self.server.server_close()
        self.thread.join(timeout=2)
        self.assertFalse(self.thread.is_alive())
        logger = self.b._METADATA_LOGGER
        if logger:
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()

    def payload(self, actor='alice', room='fixture-room', activity='Create', message='PRIVATE_FIXTURE_REQUEST'):
        return {'type': activity, 'actor': {'id': 'users/'+actor, 'name': 'Fixture Display'},
                'object': {'type': 'Note', 'id': 42,
                           'content': json.dumps({'message': message, 'reaction': '👍'})},
                'target': {'id': room}}

    def request(self, path='/hook', payload=None, *, method='POST', signed=True, headers=None, raw=None):
        raw = raw if raw is not None else json.dumps(payload if payload is not None else self.payload()).encode()
        values = dict(headers or {})
        if signed:
            nonce = 'fixture-nonce'
            values.update({'X-Nextcloud-Talk-Random': nonce,
                           'X-Nextcloud-Talk-Signature': hmac.new(b'fixture-hook-secret', nonce.encode()+raw, hashlib.sha256).hexdigest()})
        client = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        try:
            client.request(method, path, body=raw, headers=values)
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def wait_job(self, job_id):
        until = time.monotonic()+5
        while time.monotonic() < until:
            job = self.runtime.queue.get(job_id)
            assert job is not None
            if job['state'] not in {'queued', 'running'}:
                self.assertFalse(self.execution_errors, self.execution_errors)
                return job
            time.sleep(.01)
        self.fail('controlled job did not settle within five seconds')

    def test_signed_hook_reaches_real_subprocess_with_secure_defaults_and_dedup(self):
        self.assertEqual(self.import_defaults, (False, False, 'web,vision', True))
        status, receipt = self.request()
        self.assertEqual(status, 202)
        self.assertEqual(self.wait_job(receipt['job_id'])['state'], 'succeeded')
        launch = json.loads(self.capture.read_text())
        argv = launch['argv']
        self.assertEqual(argv[argv.index('--profile')+1], 'fixture')
        self.assertEqual(set(argv[argv.index('--toolsets')+1].split(',')), {'web', 'vision'})
        self.assertEqual(launch['yolo'], '0')
        self.assertNotIn('--yolo', argv)
        self.assertNotIn('--accept-hooks', argv)
        self.assertEqual(launch['mode'], 0o600)
        self.assertIn('PRIVATE_FIXTURE_REQUEST', launch['prompt'])
        self.assertNotIn(launch['prompt'], argv)
        self.assertFalse(Path(argv[argv.index('--query-file')+1]).exists())
        parts = []
        while not self.sent.empty():
            room, part = self.sent.get_nowait()
            self.assertEqual(room, 'fixture-room')
            self.assertTrue(0 < len(part) <= 32000)
            parts.append(part)
        self.assertGreater(len(parts), 1)
        answer = ''.join(parts)
        self.assertEqual(answer, 'o'*64000+'FIXTURE_FINAL_RESULT')
        self.assertLessEqual(len(answer), self.runtime.settings.output_max_chars)
        status, retry = self.request(raw=json.dumps(self.payload(), indent=2).encode())
        self.assertEqual(status, 202)
        self.assertTrue(retry['duplicate'])
        self.assertEqual(receipt['job_id'], retry['job_id'])
        self.assertEqual(len(self.runtime.queue.list()), 1)
        self.assertTrue(self.sent.empty())
        self.assertFalse(self.runtime.settings.log_conversations)
        logs = list((self.root/'logs').glob('*'))
        self.assertTrue(logs)
        for file in logs:
            content = file.read_text()
            for value in ('PRIVATE_FIXTURE_REQUEST', 'FIXTURE_FINAL_RESULT', 'Fixture Display', 'fixture-room', 'fixture-hook-secret'):
                self.assertNotIn(value, content)
        self.assertFalse((self.root/'private-content-logs').exists())

    def test_text_and_reaction_use_same_actor_and_room_admission(self):
        for activity in ('Create', 'Like'):
            for actor, room in (('mallory', 'fixture-room'), ('alice', 'other-room')):
                with self.subTest(activity=activity, actor=actor, room=room):
                    self.assertEqual(self.request(payload=self.payload(actor, room, activity))[0], 403)
        self.assertEqual(self.runtime.queue.list(), [])
        self.assertFalse(self.capture.exists())

    def test_explicit_deny_and_profile_conflict_reach_http_403(self):
        self.runtime.policy.denied = frozenset({'alice'})
        self.assertEqual(self.request()[0], 403)
        self.runtime.policy.denied = frozenset()
        self.runtime.policy.routes = {'fixture-room': {'profile': 'room-profile'}}
        self.runtime.policy.user_routes = {'alice': {'profile': 'user-profile'}}
        self.assertEqual(self.request()[0], 403)
        self.assertEqual(self.runtime.queue.list(), [])
        self.assertFalse(self.capture.exists())

    def test_operator_tool_and_profile_routes_reach_subprocess_not_payload_claims(self):
        self.runtime.policy.routes = {'fixture-room': {'profile': 'operator-profile', 'tools': ['vision']}}
        payload = self.payload()
        payload.update(profile='forged-admin', toolsets=['terminal'], is_admin=True)
        status, receipt = self.request(payload=payload)
        self.assertEqual(status, 202)
        self.assertEqual(self.wait_job(receipt['job_id'])['state'], 'succeeded')
        argv = json.loads(self.capture.read_text())['argv']
        self.assertEqual(argv[argv.index('--profile')+1], 'operator-profile')
        self.assertEqual(argv[argv.index('--toolsets')+1], 'vision')

    def test_unsigned_and_tampered_requests_never_enter_runtime(self):
        self.assertEqual(self.request(signed=False)[0], 401)
        self.assertEqual(self.request(signed=False, headers={'X-Nextcloud-Talk-Random': 'fixture-nonce',
                         'X-Nextcloud-Talk-Signature': '0'*64})[0], 401)
        self.assertEqual(self.runtime.queue.list(), [])

    def test_request_bytes_and_rate_limit_are_enforced_by_handler(self):
        self.assertEqual(self.request(raw=b'x'*1025)[0], 413)
        self.server.rate_limiter = RateLimiter(1, .000001)
        self.assertEqual(self.request(signed=False)[0], 401)
        self.assertEqual(self.request()[0], 429)
        self.assertEqual(self.runtime.queue.list(), [])

    def test_lifecycle_and_diagnostics_require_separate_auth(self):
        with mock.patch.object(self.b, 'register_appapi_talk_bot', return_value={'id': 'fixture'}) as register:
            self.assertEqual(self.request('/enabled?enabled=1', method='PUT')[0], 401)
            self.assertEqual(self.request('/init')[0], 401)
            self.assertEqual(self.request('/metrics', method='GET')[0], 401)
            register.assert_not_called()
            headers = {'AUTHORIZATION-APP-API': base64.b64encode(b':fixture-lifecycle-secret').decode(),
                       'EX-APP-ID': self.b.APP_ID, 'EX-APP-VERSION': '1.0'}
            self.assertEqual(self.request('/enabled?enabled=1', method='PUT', headers=headers)[0], 200)
            register.assert_called_once()
            self.assertEqual(self.request('/init', headers=headers)[0], 200)
            self.assertEqual(self.request('/metrics', method='GET', headers=headers)[0], 401)
            self.assertEqual(self.request('/metrics', method='GET', headers={'Authorization':'Bearer fixture-admin-secret'})[0], 200)

    def test_shared_native_profile_is_rejected_before_cli_launch(self):
        self.runtime.policy.users = frozenset({'alice', 'bob'})
        status, receipt = self.request()
        self.assertEqual(status, 202)
        row = self.runtime.queue.get(receipt['job_id'])
        assert row is not None
        until = time.monotonic()+3
        while time.monotonic() < until:
            row = self.runtime.queue.get(receipt['job_id'])
            assert row is not None
            if row['state'] == 'failed':
                break
            time.sleep(.01)
        self.assertEqual(row['state'], 'failed')
        self.assertTrue(row['needs_review'])
        self.assertEqual(self.execution_errors, ['PermissionError: shared_native_profile_requires_explicit_trust'])
        self.assertFalse(self.capture.exists())
        self.assertTrue(self.sent.empty())

    def test_lower_concurrency_than_worker_budget_starts_bounded_runtime(self):
        env = dict(self.env, TALK_BRIDGE_STATE_DIR=str(self.root/'lower-concurrency'),
                   TALK_WORKERS='2', TALK_MAX_CONCURRENT_JOBS='1')
        runtime = BridgeRuntime(self.b, env=env)
        try:
            self.assertEqual(runtime.queue.max_running, 1)
            assert runtime.pool is not None
            self.assertEqual(len(runtime.pool._threads), 1)
            self.assertTrue(all(thread.is_alive() for thread in runtime.pool._threads))
        finally:
            self.assertTrue(runtime.close(timeout=2))

    def test_delivery_receipt_bound_does_not_expand_inbound_queue_admission(self):
        ledger = self.runtime.queue
        self.assertEqual(ledger.max_payload_bytes, 2048)
        with self.assertRaisesRegex(ValueError, 'byte limit'):
            ledger.enqueue({'text': 'x'*2049}, 'oversized', 'fixture-room', 'alice')
        self.assertTrue(ledger.reserve_delivery('valid-output', {'message': 'x'*4096})['created'])
        with self.assertRaisesRegex(ValueError, 'byte limit'):
            ledger.reserve_delivery('oversized-output', {'message': 'x'*ledger.max_delivery_bytes})
        self.assertEqual(ledger.list(), [])

    def test_approval_text_and_reaction_bind_actual_actor_at_http_caller(self):
        self.runtime.policy.users = frozenset({'alice', 'bob'})
        for activity in ('Create', 'Like'):
            with self.subTest(activity=activity):
                pending = self.runtime.approvals.create('fixture-room', 'alice', 'fixture-run',
                                                       'fixture-action', 'benign fixture action')
                self.runtime.approvals.bind_prompt(pending.request_id, '42')
                text = '/approve '+pending.request_id+' once'
                status, _ = self.request(payload=self.payload('bob', activity=activity, message=text))
                self.assertEqual(status, 202)
                self.assertFalse(pending.event.is_set())
                status, response = self.request(payload=self.payload('alice', activity=activity, message=text))
                self.assertEqual(status, 202)
                self.assertTrue(response['control'])
                self.assertEqual(self.runtime.approvals.wait(pending), 'once')
        self.assertFalse(self.capture.exists())

    def test_explicit_operator_yolo_and_hooks_are_not_silently_overridden(self):
        with mock.patch.object(self.b, 'ENABLE_YOLO', True), \
             mock.patch.object(self.b, 'ACCEPT_HOOKS', True), \
             mock.patch.object(self.b, 'APPROVAL_PROMPTS', False):
            status, receipt = self.request()
            self.assertEqual(status, 202)
            self.assertEqual(self.wait_job(receipt['job_id'])['state'], 'succeeded')
        launch = json.loads(self.capture.read_text())
        self.assertEqual(launch['yolo'], '1')
        self.assertIn('--yolo', launch['argv'])
        self.assertIn('--accept-hooks', launch['argv'])
