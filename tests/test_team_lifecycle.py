"""Offline Team controls and detached result lifecycle, with real SQLite receipts."""
import json
import sys
import threading
import time
from unittest.mock import Mock

import pytest

from nextcloud_talk_hermes_bridge import bridge
from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime
from tests.test_team_mode_integration import event


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    config = {'site': 'https://example.test', 'profile': 'test', 'models': ['fixture'],
              'runtime_root': str(tmp_path), 'python_executable': sys.executable,
              'profile_home': str(tmp_path / 'profile'),
              'grants': [{'actor': a, 'room': 'room', 'project': 'project'} for a in ('alice', 'bob')]}
    env = {'TALK_BRIDGE_STATE_DIR': str(tmp_path), 'TALK_POLICY_MODE': 'secure',
           'TALK_ALLOWED_ROOMS': 'room', 'TALK_AUTHORIZED_USERS': 'alice,bob',
           'HERMES_PROFILE': 'test', 'HERMES_TOOLSETS': 'web', 'NEXTCLOUD_URL': config['site'],
           'TALK_TEAM_MODE': '1', 'TALK_TEAM_CONFIG': json.dumps(config),
           'TALK_PROCESSING_REACTIONS': '1', 'TALK_WORKERS': '1'}
    monkeypatch.setattr(bridge, 'post', Mock(return_value=201))
    monkeypatch.setattr(bridge, 'react', Mock(return_value=True))
    monkeypatch.setattr(bridge, 'handle', Mock())
    instances = []

    def open_runtime():
        rt = BridgeRuntime(bridge, env=env, team_board=Mock(), team_runner=Mock())
        instances.append(rt)
        return rt

    yield open_runtime
    instances[-1].close()


@pytest.mark.parametrize('text, hint', [
    ('Review the release every two weeks', 'one-time run'),
    ('/team project @reviewer Check this every other week', 'one-time run'),
    ('/team project Release review ETA?', '/team progress project'),
    ('/team project When will the release review finish?', '/team progress project'),
    ('Release review: how long until it finishes?', '/team progress project'),
])
def test_deferred_requests_are_controls(runtime, text, hint):
    rt = runtime()
    assert rt.accept(event(text), b'deferred').get('control')
    assert hint in bridge.post.call_args.args[1]
    rt.team.board.create.assert_not_called()
    bridge.handle.assert_not_called()


def test_instruction_receipts_survive_restart_replacement_and_removal(runtime):
    rt = runtime()
    alice, bob = rt.team.config.grants
    prefix = '/team instruct project @reviewer '
    first = event(prefix + 'short', message_id=10)
    rt.accept(first, b'original')
    rt.accept(event(prefix + 'short', message_id=11), b'same preference')
    rt.accept(event(prefix + 'long', message_id=20), b'new')
    rt.close()
    rt = runtime()
    rt.accept(first, b'retry')
    rt.accept(event(prefix + 'short', message_id=11), b'retry 2')
    assert rt.team.store.standing_instruction(alice, 'reviewer') == 'long'
    rt.accept(event(prefix + 'short', actor='bob', message_id=10), b'other')
    assert rt.team.store.standing_instruction(bob, 'reviewer') == 'short'
    key = next(r['id'] for r in rt.team.store.knowledge(alice) if r['state'] == 'active')
    rt.accept(event('/team forget-instruction project ' + key, message_id=30), b'remove')
    rt.accept(event(prefix + 'long', message_id=20), b'retry 3')
    assert not rt.team.store.standing_instruction(alice, 'reviewer')
    rt.accept(event(prefix + 'short', message_id=40), b'intentional reuse')
    assert rt.team.store.standing_instruction(alice, 'reviewer') == 'short'


@pytest.mark.parametrize('text', ['Review the release every Monday', 'Release review status?',
                                 'Schedule a release review', 'My release review failed.',
                                 'Release review is complete', 'Release review done?',
                                 'Review the release next week'])
def test_non_assignment(runtime, text):
    rt = runtime()
    msg = event(text)
    assert rt.team.parse(msg, rt.policy.evaluate(msg)) is None


@pytest.mark.parametrize('text', ['@reviewer why did the release review fail?',
                                 '@reviewer review the release weekly'])
def test_role_non_assignment_never_falls_through_to_general_tools(runtime, text):
    rt = runtime()
    assert rt.accept(event(text), b'role')['control']
    bridge.handle.assert_not_called()
    rt.team.board.create.assert_not_called()


@pytest.mark.parametrize('text', ['Please review the new release', 'Release review Sample',
                                 'Research the latest release', '@reviewer Check this draft',
                                 'Review each item in the release notes'])
def test_direct_requests(runtime, text):
    rt = runtime()
    msg = event(text)
    assert rt.team.parse(msg, rt.policy.evaluate(msg))[0] == 'start'


@pytest.mark.parametrize('outcome', ['done', 'delivery_failure', 'cancel'])
def test_terminal_reaction_after_result_post(runtime, outcome):
    rt = runtime()
    entered, release = threading.Event(), threading.Event()
    task = dict(id='task', role='reviewer', prompt='Review', parents=[], result='', status='ready')
    rt.team.board.create.return_value = ['task']
    rt.team.board.inspect.side_effect = [[task], [dict(task, status='done', result='draft')]]
    rt.team.board.claim.return_value = {'run_id': 1}
    rt.team.runner.run.return_value = dict(text='draft', input_tokens=1, output_tokens=1)

    def send(room, message, *args, **kwargs):
        if message.startswith('DRAFT'):
            entered.set()
            assert release.wait(5)
            if outcome == 'delivery_failure':
                return None
        return 201

    bridge.post.side_effect = send
    receipt = rt.accept(event('/team project @reviewer Check'), b'fixture')
    try:
        assert entered.wait(5)
        assignment, = rt.team.active
        thread = rt.team.active[assignment][1]
        deadline = time.monotonic() + 5
        while rt.queue.get(receipt['job_id'])['state'] != 'succeeded':
            assert time.monotonic() < deadline
            time.sleep(.01)
        assert [c.args[2] for c in bridge.react.call_args_list] == ['👀']
        if outcome == 'cancel':
            rt.accept(event('/team cancel project ' + assignment, message_id=2), b'cancel')
    finally:
        release.set()
    thread.join(5)
    assert not thread.is_alive()
    assert bridge.react.call_args_list[1].kwargs == {'remove': True}
    expected = {'done': ['✅'], 'delivery_failure': ['❌'], 'cancel': []}
    assert [c.args[2] for c in bridge.react.call_args_list[2:]] == expected[outcome]
    if outcome == 'done':
        assert rt.queue.get_delivery('reply:team:' + assignment + ':result')['state'] == 'sent'
