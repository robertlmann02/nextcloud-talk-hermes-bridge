"""Exercise the actual bridge runtime admission, queue, post/receipt caller."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock

from nextcloud_talk_hermes_bridge import bridge
from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime, current_execution, ExecutionContext, _CURRENT
from tests.test_team_mode import configuration, Runner, RUNTIME, PYTHON


def event(text, actor='alice', room='room', message_id=1):
    return {'token': room, 'actor_user_id': actor, 'actor_id': 'users/' + actor,
            'actor_identity': actor, 'actor_name': actor, 'message_id': message_id, 'message': text}


@unittest.skipUnless((RUNTIME / 'hermes_cli/kanban_db.py').is_file() and Path(PYTHON).is_file(),
                     'Set TEAM_TEST_RUNTIME and TEAM_TEST_PYTHON to an installed native Hermes runtime')
class TeamModeBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        config = configuration(self.root)
        # Use the same operator wire configuration as the real constructor.
        from dataclasses import asdict
        data = {'site': config.site, 'profile': config.profile,
                'grants': [{'actor': g.actor, 'room': g.room, 'project': g.project} for g in config.grants],
                'models': list(config.models), 'runtime_root': str(config.runtime_root),
                'python_executable': config.python_executable, 'profile_home': str(config.profile_home)}
        self.env = {'TALK_BRIDGE_STATE_DIR': str(self.root), 'TALK_POLICY_MODE': 'secure',
                    'TALK_ALLOWED_ROOMS': 'room,other-room', 'TALK_AUTHORIZED_USERS': 'alice,bob',
                    'HERMES_PROFILE': config.profile, 'HERMES_TOOLSETS': 'web',
                    'NEXTCLOUD_URL': config.site, 'TALK_TEAM_MODE': '1', 'TALK_TEAM_CONFIG': json.dumps(data),
                    'TALK_WORKERS': '1', 'TALK_MAX_CONCURRENT_JOBS': '1'}
        self.runner = Runner(block=True)
        self.posts = []
        self.post_lock = threading.Lock()
        self.patcher = mock.patch.object(bridge, 'post', side_effect=self.post)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)
        self.handle = mock.patch.object(bridge, 'handle')
        self.normal_handle = self.handle.start()
        self.addCleanup(self.handle.stop)
        self.runtime = BridgeRuntime(bridge, env=self.env, team_runner=self.runner)
        self.addCleanup(self.runtime.close)

    def post(self, room, text, reply_to=0, **kwargs):
        with self.post_lock:
            self.posts.append((room, text, kwargs, current_execution()))
            if '_message_result' in kwargs:
                kwargs['_message_result']['message_id'] = len(self.posts) + 100
        return 201

    def wait_for(self, predicate, timeout=30):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.02)
        self.fail('condition did not settle; queue=' + repr(self.runtime.queue.list()) + '; posts=' + repr([(p[0], p[1]) for p in self.posts]))

    def assignment(self):
        self.wait_for(lambda: self.runtime.team.active)
        return next(iter(self.runtime.team.active))

    def test_admit_async_and_live_controls_reuse_real_reply_receipt(self):
        receipt = self.runtime.accept(event('/team project release review Sample 1.0'), b'authenticated-fixture')
        self.assertFalse(receipt['duplicate'])
        assignment = self.assignment()
        self.assertTrue(self.runner.entered.wait(20))
        self.wait_for(lambda: self.runtime.queue.get(receipt['job_id'])['state'] == 'succeeded')
        # Parent queue worker is free while specialists run. Controls bypass it.
        control = self.runtime.accept(event('/team progress project ' + assignment, message_id=2), b'progress')
        self.assertTrue(control['control'])
        self.assertIn('release-researcher=running', self.posts[-1][1])
        denied = self.runtime.accept(event('/team cancel project ' + assignment, actor='bob', message_id=3), b'foreign-control')
        self.assertTrue(denied['control'])
        self.assertIn('denied', self.posts[-1][1])
        self.assertFalse(self.runtime.team.active[assignment][0].is_set())
        self.runner.release.set()
        self.wait_for(lambda: not self.runtime.team.active)
        self.normal_handle.assert_not_called()
        key = 'reply:team:' + assignment + ':result'
        remote = self.runtime.queue.get_delivery(key)
        self.assertEqual(remote['state'], 'sent')
        self.assertTrue(remote['remote_id'])
        finals = [post for post in self.posts if post[3] and post[3].delivery_id == 'team:' + assignment + ':result']
        self.assertEqual(len(finals), 1)
        self.assertIn('DRAFT — website-editor', finals[0][1])
        self.assertEqual(len(self.runner.requests), 3)
        retry = self.runtime.accept(event('/team project release review Sample 1.0'), b'retry')
        self.assertTrue(retry['duplicate'])
        self.assertEqual(len(self.runner.requests), 3)

    def test_cancel_before_final_with_actual_bridge_caller(self):
        receipt = self.runtime.accept(event('/team project release review Sample'), b'cancel-fixture')
        assignment = self.assignment()
        self.wait_for(lambda: self.runtime.queue.get(receipt['job_id'])['state'] == 'succeeded')
        self.assertEqual(self.runtime.queue.get(receipt['job_id'])['result']['assignment_id'], assignment)
        self.assertTrue(self.runner.entered.wait(20))
        control = self.runtime.accept(event('/team cancel project ' + assignment, message_id=4), b'cancel')
        self.assertTrue(control['control'])
        self.wait_for(lambda: not self.runtime.team.active)
        self.assertIsNone(self.runtime.queue.get_delivery('reply:team:' + assignment + ':result'))
        self.assertEqual(len(self.runner.requests), 1)

    def test_controls_bypass_queue_while_unrelated_ack_post_is_blocked(self):
        self.runtime.accept(event('/team project @developer first', message_id=40), b'blocked-ack-A')
        first = self.assignment()
        self.assertTrue(self.runner.entered.wait(20))
        self.wait_for(lambda: all(row['state'] == 'succeeded' for row in self.runtime.queue.list()))
        first_cancel = self.runtime.team.active[first][0]
        entered, release, returned = threading.Event(), threading.Event(), threading.Event()
        errors = []
        replies = []

        def block_second_ack(room, text, reply_to=0, **kwargs):
            execution = current_execution()
            if execution and execution.delivery_id.endswith(':accepted'):
                entered.set()
                if not release.wait(10):
                    raise TimeoutError('test ack release missing')
            return self.post(room, text, reply_to, **kwargs)

        bridge.post.side_effect = block_second_ack
        second = self.runtime.accept(event('/team project @reviewer second', message_id=41), b'blocked-ack-B')
        try:
            self.assertTrue(entered.wait(20))

            def cancel():
                try:
                    replies.append(self.runtime.accept(event('/team cancel project ' + first, message_id=42), b'cancel-A-now'))
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    returned.set()

            controller = threading.Thread(target=cancel)
            controller.start()
            self.assertTrue(returned.wait(1), 'runtime cancel blocked behind acknowledgement')
            self.assertTrue(first_cancel.is_set())
            self.assertTrue(replies[0]['control'])
            self.assertEqual(errors, [])
            self.assertEqual(self.runtime.queue.get(second['job_id'])['state'], 'running')
            self.normal_handle.assert_not_called()
        finally:
            release.set()
        self.wait_for(lambda: self.runtime.queue.get(second['job_id'])['state'] == 'succeeded')
        self.runner.release.set()
        self.wait_for(lambda: not self.runtime.team.active)

    def test_disabled_leaves_normal_adapter_and_no_team_state(self):
        self.runtime.close()
        env = dict(self.env, TALK_TEAM_MODE='0', TALK_TEAM_CONFIG='not-json', TALK_BRIDGE_STATE_DIR=str(self.root / 'disabled'))
        runtime = BridgeRuntime(bridge, env=env)
        self.addCleanup(runtime.close)
        self.assertIsNone(runtime.team)
        receipt = runtime.accept(event('/team project release review Sample'), b'default-off')
        self.wait_for(lambda: runtime.queue.get(receipt['job_id'])['state'] == 'succeeded')
        self.normal_handle.assert_called_once()
        self.assertFalse((self.root / 'disabled/team').exists())

    def test_team_final_checks_cancellation_at_actual_post_boundary(self):
        cancel = threading.Event()
        cancel.set()
        decision = self.runtime.policy.evaluate(event('fixture'))
        token = _CURRENT.set(ExecutionContext(self.runtime, 'team:fixture:result', decision, cancel))
        try:
            with self.assertRaises(InterruptedError):
                bridge._post_final('room', 'must never post')
        finally:
            _CURRENT.reset(token)
        self.assertEqual(self.posts, [])

    def test_invalid_team_request_never_falls_through_to_full_tools(self):
        receipt = self.runtime.accept(event('/team forbidden-project @developer draft'), b'bad-project')
        self.assert_settled_rejection(receipt)
        self.normal_handle.assert_not_called()
        self.assertEqual(self.runner.requests, [])
        self.assertIn('denied', self.posts[-1][1])

    def assert_settled_rejection(self, receipt):
        self.wait_for(lambda: self.runtime.queue.get(receipt['job_id'])['state'] == 'failed')
        row = self.runtime.queue.get(receipt['job_id'])
        self.assertFalse(row['needs_review'])
        self.assertEqual(row['error'], 'team_assignment_rejected')

    def test_whitespace_team_tokens_never_fall_through_to_full_tools(self):
        self.runner.block = False
        for message_id, separator in enumerate(('\t', '\n'), start=20):
            with self.subTest(separator=repr(separator)):
                receipt = self.runtime.accept(event('/team' + separator + 'project @developer draft', message_id=message_id), b'whitespace-team')
                self.wait_for(lambda: self.runtime.queue.get(receipt['job_id'])['state'] == 'succeeded')
                self.wait_for(lambda: not self.runtime.team.active)
                self.normal_handle.assert_not_called()
                self.assertEqual(len(self.runner.requests), message_id - 19)
        for message_id, text in enumerate(('/team\tforbidden-project @developer draft', '/team\nproject @unknown draft', '/team\tprogress'), start=30):
            with self.subTest(text=text):
                receipt = self.runtime.accept(event(text, message_id=message_id), b'malformed-team')
                if not receipt.get('control'):
                    self.assert_settled_rejection(receipt)
                self.normal_handle.assert_not_called()
                self.assertEqual(len(self.runner.requests), 2)
                self.assertIn('denied', self.posts[-1][1])

    def test_authenticated_knowledge_controls_use_actual_runtime_caller(self):
        with mock.patch.object(self.runtime.team.board, 'approve_fact', return_value='guarded-fixture-id') as approve:
            accepted = self.runtime.accept(event('/team approve-fact project The release color is amber.', message_id=10), b'fact')
            self.assertTrue(accepted['control'])
            self.assertIn('Project fact approved:', self.posts[-1][1])
            selected = self.runtime.team.config.scope(self.runtime.policy.evaluate(event('fixture')), 'project')
            rows = self.runtime.team.store.knowledge(selected)
            self.assertEqual(rows[0]['state'], 'active')
            approve.assert_called_once_with(selected, rows[0]['id'])
            self.runtime.accept(event('/team approve-fact ungranted Other fact.', message_id=11), b'denied-fact')
            self.assertIn('denied', self.posts[-1][1])
            self.assertEqual(approve.call_count, 1)
        response = self.runtime.accept(event('/team instruct project @developer Prefer short explanations.', message_id=12), b'instruction')
        self.assertTrue(response['control'])
        self.assertEqual(self.runtime.team.store.standing_instruction(selected, 'developer'), 'Prefer short explanations.')
        self.runtime.accept(event('/team knowledge project', actor='bob', message_id=13), b'foreign-knowledge')
        self.assertNotIn('amber', self.posts[-1][1])
        self.runtime.accept(event('/team schedule project daily release review', message_id=14), b'disabled-schedule')
        self.assertIn('recurrence is disabled', self.posts[-1][1])
        self.normal_handle.assert_not_called()
        self.assertEqual(self.runner.requests, [])


if __name__ == '__main__':
    unittest.main()
