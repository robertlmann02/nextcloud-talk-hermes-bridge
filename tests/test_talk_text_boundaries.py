"""Offline regressions for Talk commands, literal inbound text and CLI framing."""
import json
from unittest.mock import patch

import pytest


@pytest.fixture
def bridge(monkeypatch):
    monkeypatch.setenv('TALK_BOT_SECRET', 'test-secret')
    monkeypatch.setenv('NEXTCLOUD_URL', 'https://nextcloud.example.test')
    from nextcloud_talk_hermes_bridge import bridge
    return bridge


@pytest.mark.parametrize('text', [
    'new', 'reset', 'New project ideas', 'reset my password', 'new-line', 'bridge reset this',
    'Explain /reset', 'Do not /new', '/reset\nnot a command', 'help me debug',
    'status of the build?', 'send a report', '<example>/reset</example>',
])
def test_prose_is_not_a_bridge_command(bridge, text):
    with patch.object(bridge, 'reset_context') as reset:
        assert bridge.handle_slash_command({'message': text, 'token': 'room'}, 'test') is None
        reset.assert_not_called()


def test_commands_and_approval_arguments(bridge):
    parse = bridge._extract_slash_command
    assert parse(f'@{bridge.ASSISTANT_NAME} /new') == ('new', '')
    assert parse('Assistant !reset') == ('reset', '')
    assert parse('bridge status') == ('status', '')
    assert parse('/approve request-id once') == ('approve', 'request-id once')
    assert parse('/deny request-id') == ('deny', 'request-id')


@pytest.mark.parametrize('text', [
    'if a < b and c > d: return x_y ** 2', 'vector<T> and <user@example.org>',
    '```html\n<b>x</b> <input> &amp; <T>\n```', '`x < y && y > z`',
    'Use <placeholder> or <tag attr="v">text</tag>',
])
def test_literal_message_survives_extraction(bridge, text):
    for content in (text, json.dumps({'message': text})):
        event = bridge.extract({'type': 'Create', 'actor': {'id': 'users/test'},
                                'target': {'id': 'room'}, 'object': {'id': 1, 'content': content}})
        assert event['message'] == text


@pytest.mark.parametrize('text', [
    'Query: SELECT 1\nResult: one', 'Before\nQuery: what?\nAfter',
    'Query: examples\nInitializing agent...',
    'Resume this session with: hermes --resume example',
    'Query: demo\nInitializing agent...\nThis is a CLI tutorial.',
    'Provider: example\nModel: example\nMessages: 2\nDuration: 4s',
    '```yaml\nsession_id: demo\n```\n╭──╮\n│ok│\n╰──╯',
    'The branch is 3 commits behind.\nMore tools · more skills · more time.',
])
def test_answer_is_not_cli_metadata(bridge, text):
    assert bridge.clean(text) == text


def test_framed_cli_query_does_not_leak_or_consume_answer(bridge):
    transcript = ('Query: private prompt\nprivate context\nInitializing agent...\n'
                  'Query: SELECT 1\nResult: one\nResume this session with: hermes --resume abc')
    assert bridge.clean(transcript) == 'Query: SELECT 1\nResult: one'
