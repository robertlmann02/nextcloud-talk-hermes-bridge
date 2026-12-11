"""Reference regressions use fake responses, never a real account or server."""
import io
import json
from email.message import Message
import unittest
import urllib.error
import urllib.parse
from unittest import mock


class ReferenceIdTests(unittest.TestCase):
    def setUp(self):
        from nextcloud_talk_hermes_bridge import bridge
        self.bridge = bridge
        for name, value in (('NEXTCLOUD_URL', 'https://nextcloud.example.test'),):
            patcher = mock.patch.object(bridge, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (('talk_bot_secret', 'fixture-only-secret'), ('log', None)):
            patcher = mock.patch.object(bridge, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def response(data=None):
        response = mock.MagicMock()
        response.status = 201
        response.read.return_value = json.dumps({'ocs': {'meta': {'status': 'ok', 'statuscode': 100}, 'data': data}}).encode()
        response.__enter__.return_value = response
        return response

    def posted_reference(self, **kwargs):
        with mock.patch.object(self.bridge.urllib.request, 'urlopen', return_value=self.response()) as send:
            result = self.bridge.post('fixture-room', 'fixture message', **kwargs)
        self.assertEqual(result, 201)
        self.assertEqual(send.call_count, 1)
        request = send.call_args.args[0]
        self.assertEqual(request.get_method(), 'POST')
        fields = urllib.parse.parse_qs(request.data.decode())
        self.assertEqual(fields['message'], ['fixture message'])
        return fields.get('referenceId', [''])[0]

    def test_missing_reference_is_generated(self):
        self.assertRegex(self.posted_reference(), r'^[0-9a-f]{64}$')

    def test_explicit_empty_reference_is_generated(self):
        self.assertRegex(self.posted_reference(reference_id=''), r'^[0-9a-f]{64}$')

    def test_whitespace_reference_is_generated(self):
        self.assertRegex(self.posted_reference(reference_id='  '), r'^[0-9a-f]{64}$')

    def test_existing_reference_is_preserved(self):
        self.assertEqual(self.posted_reference(reference_id='stable-fixture-42'), 'stable-fixture-42')

    def test_null_data_does_not_repost_or_invent_receipt(self):
        receipt = {}
        self.assertRegex(self.posted_reference(reference_id='', _message_result=receipt), r'^[0-9a-f]{64}$')
        self.assertNotIn('message_id', receipt)

    def test_reply_fallback_preserves_generated_reference(self):
        rejection = urllib.error.HTTPError('https://nextcloud.example.test', 400, 'fixture rejected reply', Message(), io.BytesIO(b'{}'))
        self.addCleanup(rejection.close)
        with mock.patch.object(self.bridge.urllib.request, 'urlopen', side_effect=[rejection, self.response()]) as send:
            self.assertEqual(self.bridge.post('fixture-room', 'fixture message', reply_to=42, reference_id=''), 201)
        self.assertEqual(send.call_count, 2)
        fields = [urllib.parse.parse_qs(call.args[0].data.decode()) for call in send.call_args_list]
        reference = fields[0].get('referenceId', [''])[0]
        self.assertRegex(reference, r'^[0-9a-f]{64}$')
        self.assertEqual(fields[1]['referenceId'], [reference])
        self.assertIn('replyTo', fields[0])
        self.assertNotIn('replyTo', fields[1])


if __name__ == '__main__':
    unittest.main()
