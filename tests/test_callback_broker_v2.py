"""Offline Talk callback broker tests, including actual approval authorization."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest

from nextcloud_talk_hermes_bridge.approvals import ApprovalManager
from nextcloud_talk_hermes_bridge.callbacks import CallbackBroker, get_broker
from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime
from nextcloud_talk_hermes_bridge.sdk_client import Binding, CallbackRequest, SDKClient


class Adapter:
    def __init__(self):
        self.cards = []
        self.status = 201

    def _redact_approval_text(self, text):
        return text

    def post(self, room, text, **kwargs):
        self.cards.append((room, text))
        return self.status


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.adapter = Adapter()
        self.runtime = SimpleNamespace(adapter=self.adapter, _closed=False,
            settings=SimpleNamespace(approval_timeout=1),
            policy=SimpleNamespace(legacy=False, evaluate=lambda e: SimpleNamespace(allowed=True)),
            approvals=ApprovalManager(), env={'TALK_ALLOW_PERSISTENT_APPROVALS': '1'})
        self.runtime.request_approval = lambda r, e: BridgeRuntime.request_approval(self.runtime, r, e)
        self.execution = SimpleNamespace(runtime=self.runtime, job_id='job',
            decision=SimpleNamespace(actor_id='owner', room_id='room'), cancellation=threading.Event())
        self.broker = CallbackBroker(self.runtime, timeout=1)
        self.cancel = threading.Event()
        self.binding = Binding('job', 'owner', 'room')
        self.threads = []

    def tearDown(self):
        self.cancel.set()
        self.execution.cancellation.set()
        for thread in self.threads:
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def request(self, kind='clarify', **changes):
        values = dict(kind=kind, id='native-id-00000001', display='Which color?',
                      binding=self.binding, cancel_event=self.cancel, _send=lambda f: None)
        values.update(changes)
        return CallbackRequest(**values)

    def start(self, request=None, execution=None):
        result = []
        thread = threading.Thread(target=lambda: result.append(self.broker.callback(
            request or self.request(), execution or self.execution)))
        self.threads.append(thread)
        thread.start()
        deadline = time.monotonic() + 2
        while not self.adapter.cards and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(.001)
        self.assertTrue(self.adapter.cards)
        card = self.adapter.cards[-1][1]
        ident = card.split()[3 if card.startswith('Protected action approval ') else 1].rstrip(':')
        return thread, result, ident

    def answer(self, ident, value='blue', **changes):
        return self.broker.resolve(dict(token='room', actor_id='owner',
            message='/answer ' + ident + ' ' + value, **changes))

    def test_one_broker_per_runtime(self):
        self.assertIs(get_broker(self.runtime), get_broker(self.runtime))

    def test_owner_answers_once_without_native_id_exposure(self):
        thread, result, ident = self.start()
        self.assertEqual(len(ident), 48)
        self.assertNotIn('native-id', self.adapter.cards[0][1])
        self.assertIn('/answer ' + ident + ' <your answer>', self.adapter.cards[0][1])
        self.assertTrue(self.answer(ident, 'blue with spaces'))
        self.assertTrue(self.answer(ident, 'red'))
        thread.join(1)
        self.assertEqual(result, ['blue with spaces'])
        self.assertFalse(self.broker._cards)

    def test_actor_room_run_and_display_identity_cannot_answer(self):
        thread, result, ident = self.start()
        events = [dict(token='room', actor_id='intruder'),
                  dict(token='other', actor_id='owner'),
                  dict(token='room', actor_id='owner', run_id='old-job'),
                  dict(token='room', actor_id='intruder', actor='owner'),
                  dict(token='room', actor_id='owner', actor_user_id='intruder')]
        for event in events:
            self.assertTrue(self.broker.resolve(dict(message='/answer ' + ident + ' red', **event)))
            self.assertTrue(thread.is_alive())
        self.assertFalse(result)
        self.answer(ident)
        thread.join(1)
        self.assertEqual(result, ['blue'])

    def test_policy_revocation_blocks_answer(self):
        thread, result, ident = self.start()
        self.runtime.policy.evaluate = lambda e: SimpleNamespace(allowed=False)
        self.answer(ident)
        self.assertTrue(thread.is_alive())
        self.assertEqual(result, [])

    def test_timeout_removes_and_consumes_stale_card(self):
        self.broker.timeout = .05
        thread, result, ident = self.start()
        thread.join(1)
        self.assertEqual(result, [''])
        self.assertTrue(self.answer(ident))
        self.assertFalse(self.broker._cards)

    def test_cancel_removes_and_never_returns_answer(self):
        for which in ('request', 'execution'):
            with self.subTest(which=which):
                self.adapter.cards.clear()
                self.cancel.clear()
                self.execution.cancellation.clear()
                thread, result, ident = self.start()
                (self.cancel if which == 'request' else self.execution.cancellation).set()
                self.answer(ident)
                thread.join(1)
                self.assertEqual(result, [''])
                self.assertFalse(self.broker._cards)

    def test_runtime_close_invalidates(self):
        thread, result, ident = self.start()
        self.runtime._closed = True
        self.answer(ident)
        thread.join(1)
        self.assertEqual(result, [''])

    def test_capacity_and_same_run_are_bounded(self):
        self.broker.max_pending = 1
        thread, result, ident = self.start()
        self.assertEqual(self.broker.callback(self.request(), self.execution), '')
        self.assertEqual(len(self.adapter.cards), 1)
        self.answer(ident)
        thread.join(1)
        self.assertEqual(result, ['blue'])

    def test_global_capacity_rejects_another_run(self):
        self.broker.max_pending = 1
        thread, result, ident = self.start()
        other = SimpleNamespace(runtime=self.runtime, job_id='other-job',
            decision=self.execution.decision, cancellation=threading.Event())
        request = self.request(binding=Binding('other-job', 'owner', 'room'))
        self.assertEqual(self.broker.callback(request, other), '')
        self.assertEqual(len(self.adapter.cards), 1)
        self.answer(ident)
        thread.join(1)

    def test_stale_card_cannot_answer_new_callback(self):
        thread, result, old = self.start()
        self.answer(old)
        thread.join(1)
        self.adapter.cards.clear()
        thread, result, current = self.start()
        self.assertNotEqual(old, current)
        self.answer(old, 'stale')
        self.assertTrue(thread.is_alive())
        self.answer(current, 'new')
        thread.join(1)
        self.assertEqual(result, ['new'])

    def test_oversized_answer_leaves_callback_unresolved(self):
        self.broker.max_answer_bytes = 4
        thread, result, ident = self.start()
        self.answer(ident, 'oversized')
        self.assertTrue(thread.is_alive())
        self.answer(ident, 'blue')
        thread.join(1)
        self.assertEqual(result, ['blue'])

    def test_mismatched_request_execution_refused(self):
        self.assertEqual(self.broker.callback(self.request(binding=Binding('old', 'owner', 'room')), self.execution), '')
        self.assertEqual(self.adapter.cards, [])

    def test_failed_post_and_unsafe_display_no_live_card(self):
        self.adapter.status = 500
        self.assertEqual(self.broker.callback(self.request(), self.execution), '')
        self.assertFalse(self.broker._cards)
        self.adapter.cards.clear()
        self.assertEqual(self.broker.callback(self.request(display='password: do not publish'), self.execution), '')
        self.assertEqual(self.adapter.cards, [])

    def test_all_answer_controls_consumed_but_not_other_messages(self):
        for text in ('/answer', '/answer old', '/answer old blue', ' /answer old blue '):
            self.assertTrue(self.broker.resolve(dict(token='room', actor_id='owner', message=text)))
        self.assertTrue(self.broker.resolve(dict(message='/answer old blue')))
        self.assertFalse(self.broker.resolve(dict(message='ordinary text')))
        self.assertFalse(self.broker.resolve(dict(message='/answer old blue', event_kind='reaction_added')))

    def test_real_runtime_approval_auth_and_once_only(self):
        thread, result, ident = self.start(self.request(kind='approval', display='Fixture\nChoice [o/s/a/d]:'))
        pending = self.runtime.approvals._pending[ident]
        self.assertEqual(pending.allowed_decisions, frozenset({'once'}))
        self.assertTrue(self.runtime.approvals.resolve_text('room', 'intruder', '/approve ' + ident + ' once'))
        self.assertFalse(pending.resolved)
        self.assertTrue(thread.is_alive())
        self.assertTrue(self.runtime.approvals.resolve_text('room', 'owner', '/approve ' + ident + ' always'))
        self.assertFalse(pending.resolved)
        self.assertTrue(thread.is_alive())
        self.assertTrue(self.runtime.approvals.resolve_text('room', 'owner', '/approve ' + ident + ' once'))
        thread.join(1)
        self.assertEqual(result, ['once'])

    def test_approval_cancel_denies(self):
        thread, result, ident = self.start(self.request(kind='approval'))
        self.cancel.set()
        thread.join(1)
        self.assertEqual(result, ['deny'])

    def test_real_sdk_subprocess_broker_roundtrip(self):
        with TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            home = Path(tmp)
            entry = home / 'fixture.py'
            entry.write_text("""import json,sys
s=json.loads(sys.stdin.readline()); b=s['binding']
print(json.dumps(dict(type='clarify', id='native-clarify-0001', display='Which color?', **b)), flush=True)
r=json.loads(sys.stdin.readline()); assert r['value']=='blue'
print(json.dumps(dict(type='approval', id='native-approval-0001', display='Non-executing fixture', **b)), flush=True)
r=json.loads(sys.stdin.readline()); assert r['value']=='once'
print(json.dumps(dict(type='result', exit_code=0, text='completed', **b)), flush=True)
""")
            client = SDKClient(sys.executable, runtime_root=home, profile_home=home / 'profile',
                state_home=home / 'state', entry_path=entry, toolsets=[], hard_timeout=3,
                env={'HOME': tmp, 'HERMES_HOME': tmp + '/profile', 'TMPDIR': tmp})
            output = []
            thread = threading.Thread(target=lambda: output.append(client.run('fixture', binding=self.binding,
                callback=lambda request: self.broker.callback(request, self.execution))))
            self.threads.append(thread)
            thread.start()
            deadline = time.monotonic() + 2
            while len(self.adapter.cards) < 1 and time.monotonic() < deadline:
                time.sleep(.001)
            self.assertEqual(len(self.adapter.cards), 1)
            ident = self.adapter.cards[0][1].split()[1].rstrip(':')
            self.answer(ident)
            while len(self.adapter.cards) < 2 and time.monotonic() < deadline:
                time.sleep(.001)
            self.assertEqual(len(self.adapter.cards), 2)
            approval_id = self.adapter.cards[1][1].split()[3].rstrip(':')
            self.assertTrue(self.runtime.approvals.resolve_text('room', 'owner', '/approve ' + approval_id + ' once'))
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertEqual(output[0].stdout, 'completed', output)


if __name__ == '__main__':
    unittest.main()
