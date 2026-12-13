"""Controlled OCS readback contracts, not live Talk delivery acceptance."""
import json
from unittest.mock import patch

import pytest

from nextcloud_talk_hermes_bridge.artifacts import Scope
from nextcloud_talk_hermes_bridge.talk_client import PrivateTalkClient, TransportError, parse_ocs

REF = 'r' * 32
TEXT = 'fixture final answer'


def client():
    return PrivateTalkClient('https://cloud.example.invalid', Scope('actor','room','owner','job'),
                             owner_username='owner', owner_password='fixture-password', bot_secret='fixture-bot')


def body(rows):
    return json.dumps({'ocs':{'meta':{'status':'ok','statuscode':100},'data':rows}}).encode()


def row(**changes):
    return {'id':31,'actorType':'bots','token':'room','referenceId':REF,'message':TEXT} | changes


def test_exact_readback_returns_real_id_without_posting():
    instance = client()
    with patch.object(instance,'_request',return_value=body([row()])) as request:
        assert instance.resolve_post_receipt(REF,TEXT) == {'message_id':31}
        args, kwargs = request.call_args
        assert args[0] == 'GET'
        assert '/chat/room?' in args[1]
        assert kwargs['cap'] == 2_097_152
        assert 'Authorization' in kwargs['headers']


@pytest.mark.parametrize('rows', [[],[row(),row()], [row(actorType='users')], [row(token='other')],
                                  [row(referenceId='other')], [row(message='changed')], [row(id=True)],
                                  [row(id='031')], [row(id='-1')], [row(id=None)], {}, None])
def test_unconfirmed_readback_never_fabricates_receipt(rows):
    instance=client()
    with patch.object(instance,'_request',return_value=body(rows)):
        with pytest.raises(TransportError,match='post_receipt_unconfirmed'):
            instance.resolve_post_receipt(REF,TEXT)


@pytest.mark.parametrize('reference', ['',None,'short','r'*129,'bad/reference/is/not/allowed'])
def test_bad_reference_fails_before_network(reference):
    instance=client()
    with patch.object(instance,'_request') as request:
        with pytest.raises(TransportError,match='receipt_fields_invalid'):
            instance.resolve_post_receipt(reference,TEXT)
        request.assert_not_called()


def test_readback_limit_is_explicit_and_default_remains_bounded():
    large=body([row(message='x'*70000)])
    with pytest.raises(TransportError,match='response_size_denied'):
        parse_ocs(large)
    assert isinstance(parse_ocs(large,max_bytes=2_097_152),list)
    with pytest.raises(TransportError,match='response_limit_invalid'):
        parse_ocs(b'{}',max_bytes=2_097_153)
