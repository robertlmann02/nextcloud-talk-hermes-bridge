import base64
import concurrent.futures
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import tempfile
import unittest
from email.message import Message
from nextcloud_talk_hermes_bridge import security as s, events as e
from nextcloud_talk_hermes_bridge.logging_config import configure_logging, redact, MetadataFormatter


class SecurityTests(unittest.TestCase):
    def app_headers(self, user='', secret='fixture', app='bridge'):
        return {'AUTHORIZATION-APP-API': base64.b64encode((user + ':' + secret).encode()).decode(),
                'EX-APP-ID': app, 'EX-APP-VERSION': '1.0'}

    def test_appapi_system_lifecycle_contract(self):
        headers = self.app_headers()
        self.assertEqual(s.authenticate_appapi(headers, 'fixture', 'bridge').user_id, '')
        self.assertTrue(s.authorize_lifecycle('PUT', '/enabled', headers, 'fixture', 'bridge'))
        self.assertTrue(s.authorize_lifecycle('POST', '/init', headers, 'fixture', 'bridge'))

    def test_appapi_authenticated_user(self):
        self.assertEqual(s.authenticate_appapi(self.app_headers('alice'), 'fixture', 'bridge').user_id, 'alice')

    def test_appapi_bad_or_missing_credentials(self):
        for headers in ({}, self.app_headers(secret='wrong'), {'AUTHORIZATION-APP-API': '%%%'}):
            self.assertIsNone(s.authenticate_appapi(headers, 'fixture', 'bridge'))
        self.assertIsNone(s.authenticate_appapi(self.app_headers(), ''))

    def test_appapi_requires_matching_application_headers(self):
        self.assertIsNone(s.authenticate_appapi(self.app_headers(app='other'), 'fixture', 'bridge'))
        headers = self.app_headers(); del headers['EX-APP-VERSION']
        self.assertIsNone(s.authenticate_appapi(headers, 'fixture', 'bridge'))

    def test_lifecycle_public_health_not_mutations(self):
        self.assertTrue(s.authorize_lifecycle('GET', '/heartbeat', {}, ''))
        self.assertFalse(s.authorize_lifecycle('PUT', '/enabled', {}, 'fixture'))
        self.assertFalse(s.authorize_lifecycle('POST', '/init', {}, 'fixture'))
        self.assertFalse(s.authorize_lifecycle('DELETE', '/health', {}, 'fixture'))

    def test_talk_hmac_valid_tamper_and_empty_secret(self):
        raw = b'{"x":1}'; rnd = 'fixture-random'
        sig = hmac.new(b'fixture', rnd.encode() + raw, hashlib.sha256).hexdigest()
        headers = {'x-nextcloud-talk-random': rnd, 'X-Nextcloud-Talk-Signature': sig.upper()}
        self.assertTrue(s.verify_talk_hmac(headers, raw, 'fixture'))
        self.assertFalse(s.verify_talk_hmac(headers, raw+b' ', 'fixture'))
        self.assertFalse(s.verify_talk_hmac(headers, raw, ''))
        headers['x-nextcloud-talk-random'] = 'x'*257
        self.assertFalse(s.verify_talk_hmac(headers, raw, 'fixture'))

    def test_bearer_separate_auth(self):
        self.assertTrue(s.verify_bearer({'Authorization': 'Bearer fixture'}, 'fixture'))
        self.assertFalse(s.verify_bearer({'AUTHORIZATION-APP-API': 'fixture'}, 'fixture'))
        self.assertFalse(s.verify_bearer({}, ''))

    def test_duplicate_headers_rejected(self):
        headers = Message(); headers['Content-Length']='4'; headers['Content-Length']='5'
        with self.assertRaises(s.SecurityError): s.validated_content_length(headers)
        self.assertFalse(s.verify_bearer({'Authorization':'Bearer fixture', 'authorization':'Bearer fixture'}, 'fixture'))

    def test_body_bounds_and_framing(self):
        self.assertEqual(s.validated_content_length({'Content-Length':'4'}, 4),4)
        for value in ('-1', ' 3', '1,2', '1.0', '99999999999999', '0', ''):
            with self.subTest(value=value), self.assertRaises(s.SecurityError):
                s.validated_content_length({'Content-Length':value}, 4)
        with self.assertRaises(s.SecurityError): s.validated_content_length({'Content-Length':'5'},4)
        with self.assertRaises(s.SecurityError): s.validated_content_length({'Content-Length':'4','Transfer-Encoding':'chunked'})

    def test_json_rejects_duplicate_deep_wide_nonobject(self):
        for raw in (b'[]', b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e999}', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises(s.SecurityError): e.parse_json_body(raw)
        for raw, kwargs in ((b'{"x":[[[[1]]]]}',{'max_depth':2}), (b'{"x":[1,2,3]}',{'max_nodes':3}), (b'{"x":"1234"}',{'max_string':3})):
            with self.assertRaises(s.SecurityError): e.parse_json_body(raw, **kwargs)
        self.assertEqual(e.parse_json_body(b'{"x":1}'), {'x':1})

    def test_event_identity_never_display_name(self):
        with self.assertRaises(s.SecurityError): e.validate_event({'token':'room','actor':'alice'})
        with self.assertRaises(s.SecurityError): e.validate_event({'token':'room','actor_id':'alice','message':'x'*28001})
        self.assertEqual(e.validate_event({'token':'room','actor_id':'alice'}),('room','alice'))

    def test_dedup_scopes_and_requires_identity(self):
        event={'token':'room','actor_id':'alice','event_id':'one'}
        first=e.event_key(event)
        self.assertNotEqual(first,e.event_key(dict(event,token='other')))
        self.assertNotEqual(first,e.event_key(dict(event,actor_id='bob')))
        del event['event_id']
        with self.assertRaises(s.SecurityError):e.event_key(event)
        self.assertEqual(e.event_key(event,b'payload'),e.event_key(event,b'payload'))

    def test_rate_limit_refill_and_cardinality(self):
        now=[0.0]; limiter=s.RateLimiter(2,1,max_keys=1,idle_seconds=10,clock=lambda:now[0])
        self.assertTrue(limiter.allow('a'));self.assertTrue(limiter.allow('a'))
        self.assertFalse(limiter.allow('a'));self.assertFalse(limiter.allow('b'))
        now[0]=1; self.assertTrue(limiter.allow('a'))
        now[0]=12; self.assertTrue(limiter.allow('b'))

    def test_rate_limit_concurrent_bound(self):
        limiter=s.RateLimiter(10,0.000001)
        with concurrent.futures.ThreadPoolExecutor(20) as pool:
            self.assertEqual(sum(pool.map(lambda _:limiter.allow('actor'),range(100))),10)

    def test_metadata_logs_rotation_and_permissions(self):
        with tempfile.TemporaryDirectory() as root:
            directory=Path(root)/'logs'; logger=configure_logging(directory,'fixture.metadata',max_bytes=180,backups=2)
            for _ in range(10):
                logger.error('private conversation fixture-secret',extra={'event':'request.finished','metadata':{'status':202,'prompt':'fixture-secret','token':'private','time':'override'}},exc_info=True)
            for handler in logger.handlers:handler.close()
            files=list(directory.iterdir())
            self.assertGreater(len(files),1);self.assertLessEqual(len(files),3)
            self.assertEqual(directory.stat().st_mode & 0o777,0o700)
            for file in files:
                self.assertEqual(file.stat().st_mode & 0o777,0o600)
                text=file.read_text();self.assertNotIn('fixture-secret',text);self.assertNotIn('private',text)
                for line in text.splitlines(): self.assertEqual(json.loads(line)['status'],202)

    def test_log_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            target=Path(root)/'target';target.write_text('unchanged')
            directory=Path(root)/'logs';directory.mkdir();(directory/'bridge.jsonl').symlink_to(target)
            with self.assertRaises(OSError):configure_logging(directory,'fixture.symlink')
            self.assertEqual(target.read_text(),'unchanged')

    def test_redaction_and_reserved_metadata(self):
        self.assertNotIn('fixture',redact('Bearer fixture password=fixture',['fixture']))
        record=logging.LogRecord('x',20,'',1,'private %s',('content',),None)
        record.event='bad private event'; record.metadata={'route':[], 'time':'override', 'stdout':'private'}
        result=json.loads(MetadataFormatter().format(record))
        self.assertEqual(result['event'],'diagnostic');self.assertNotIn('stdout',result)
