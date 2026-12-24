"""Offline follow-ups to the release review, using its isolated fixtures."""
import json
from unittest.mock import MagicMock, Mock

import pytest

from tests.test_talk_bridge_review import accept, bridge, isolated, room, settle, team


@pytest.mark.parametrize('text', ['New York weather today?', 'Explain /reset', 'Help me plan',
                                  'Stop changing the draft', 'Approve the design', 'Deny access to this file'])
def test_prose_reaches_model(room, text):
    assert settle(room, accept(room, text))['state'] == 'succeeded'
    bridge.HermesClient.from_env.return_value.run.assert_called_once()


@pytest.mark.parametrize('required', ['0', '1'])
def test_memory_policy_and_recovery(room, tmp_path, monkeypatch, caplog, required):
    bad = tmp_path / 'private-marker'
    bad.touch()
    monkeypatch.setenv('TALK_LOCAL_MEMORY_CONTEXT', '1')
    monkeypatch.setenv('TALK_MEMORY_REQUIRED', required)
    monkeypatch.setenv('TALK_MEMORY_DB_PATH', str(bad / 'db'))
    first = settle(room, accept(room, 'Draft a letter'))
    assert not first['needs_review']
    assert first['state'] == ('failed' if required == '1' else 'succeeded')
    assert 'memory unavailable' in caplog.text and bad.name not in caplog.text
    if required == '1':
        bridge.HermesClient.from_env.return_value.run.assert_not_called()
        assert first['error'] == 'required_memory_unavailable'
        assert 'not started' in bridge.post.call_args.args[1]
    monkeypatch.setenv('TALK_MEMORY_DB_PATH', str(tmp_path / 'ok.db'))
    assert settle(room, accept(room, 'Try a different draft', 2))['state'] == 'succeeded'


def test_post_commit_sync_error(room, monkeypatch):
    sync = Mock(side_effect=[None, RuntimeError('private'), None, None])
    monkeypatch.setattr(bridge, 'sync_local_memory_message', sync)
    assert settle(room, accept(room, 'Draft a letter'))['state'] == 'succeeded'
    assert settle(room, accept(room, 'Continue that', 2))['state'] == 'succeeded'
    assert bridge.post.call_count == 2


@pytest.mark.parametrize('ok', [True, False])
@pytest.mark.parametrize('command', [True, False])
def test_history_after_delivery(room, monkeypatch, ok, command):
    marker = 'CHECK_VISIBILITY_85'
    ask = Mock(side_effect=[marker * 2000, 'next'] if not command else ['next'])
    monkeypatch.setattr(bridge, 'ask', ask)
    monkeypatch.setattr(bridge, 'handle_slash_command', Mock(side_effect=[marker if command else None, None]))
    def response(success):
        wire = MagicMock(status=200)
        wire.__enter__.return_value = wire
        meta = {'status': 'ok', 'statuscode': 200} if success else {'status': 'failure', 'statuscode': 400}
        wire.read.return_value = json.dumps({'ocs': {'meta': meta, 'data': None}}).encode()
        return wire
    # Restore the actual sender; only the network boundary is mocked.
    monkeypatch.setattr(bridge, 'post', original_post)
    wire = bridge.urllib.request.urlopen
    wire.side_effect = ([] if command else [response(True)]) + [response(ok), response(True)]
    first = settle(room, accept(room, '/help' if command else 'Draft a note'))
    assert first['state'] == ('succeeded' if ok else 'failed')
    assert bool(first['needs_review']) == (not ok)
    assert settle(room, accept(room, 'Continue that', 2))['state'] == 'succeeded'
    assert (marker in ask.call_args.args[2]) == ok
    assert wire.call_count == (2 if command else 3)


original_post = bridge.post


def test_media_text_is_not_transport_markup(isolated, monkeypatch):
    marker = '<b>literal</b> &amp; {@example}'
    monkeypatch.setattr(bridge, 'transcribe_from_talk_params', Mock(return_value=marker))
    content = {'message': '{file}', 'parameters': {'file': {'name': 'audio.mp3'}}}
    payload = {'type': 'Create', 'actor': {'id': 'users/alice'}, 'target': {'id': 'room'},
               'object': {'type': 'Note', 'id': 12, 'content': json.dumps(content)}}
    assert marker in bridge.extract(payload)['message']


@pytest.mark.parametrize('text, expected', [('Review the release every Friday', 'one-time'),
                                           ('Why did my release review fail?', 'assignment ID')])
def test_team_guidance(team, text, expected):
    assert accept(team, text).get('control')
    assert expected in bridge.post.call_args.args[1]
    bridge.handle.assert_not_called()
    team.team.board.create.assert_not_called()


def test_control_replay_returns_original_receipt_without_second_send(team):
    prefix = '/team instruct project @reviewer '
    first = accept(team, prefix + 'brief', 10)
    accept(team, prefix + 'long', 20)
    replay = accept(team, prefix + 'brief', 10)
    assert replay['outcome'] == first['outcome']
    assert replay['duplicate'] and bridge.post.call_count == 2
    assert team.team.store.standing_instruction(team.team.config.grants[0], 'reviewer') == 'long'
