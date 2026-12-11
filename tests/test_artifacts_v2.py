"""Isolated exports tests: mock transports + literal loopback only."""
import base64
from contextlib import closing
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.parse
import wave
import zipfile

from nextcloud_talk_hermes_bridge.artifacts import (
    ArtifactError, ArtifactPublisher, Grant, Limits, Scope, _snapshot,
)
from nextcloud_talk_hermes_bridge.talk_client import PrivateTalkClient, TransportError, parse_ocs

SCRATCH = Path(os.environ.get('TMPDIR', str(Path.home() / '.hermes/cache/scratch')))
SCRATCH.mkdir(parents=True, exist_ok=True, mode=0o700)


def docx(extra=None, compression=zipfile.ZIP_DEFLATED):
    output = io.BytesIO()
    entries = {'[Content_Types].xml': '<Types/>', '_rels/.rels': '<Relationships/>',
               'word/document.xml': '<document><p>Fixture export</p></document>'}
    entries.update(extra or {})
    with zipfile.ZipFile(output, 'w', compression=compression) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return output.getvalue()


def wav():
    output = io.BytesIO()
    with wave.open(output, 'wb') as audio:
        audio.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
        audio.writeframes(b'\x01\x00' * 800)
    return output.getvalue()


class TestLedger:
    """Actual SQLite durability fixture; not the production queue adapter."""
    __test__ = False
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS ledger(scope TEXT,key TEXT,digest TEXT,state TEXT,PRIMARY KEY(scope,key))')

    def args(self, scope, key, digest):
        return json.dumps(scope.__dict__, sort_keys=True), key, digest

    def reserve(self, scope, key, digest):
        s, k, d = self.args(scope, key, digest)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT digest,state FROM ledger WHERE scope=? AND key=?', (s, k)).fetchone()
            if row:
                if row[0] != d:
                    raise ArtifactError('delivery_conflict')
                return row[1]
            db.execute('INSERT INTO ledger VALUES(?,?,?,?)', (s, k, d, 'pending'))
            return 'new'

    def update(self, scope, key, digest, state):
        s, k, d = self.args(scope, key, digest)
        with closing(sqlite3.connect(self.path)) as db, db:
            assert db.execute('UPDATE ledger SET state=? WHERE scope=? AND key=? AND digest=?',
                              (state, s, k, d)).rowcount == 1
    def pending(self, *args): self.update(*args, 'pending')
    def sent(self, *args): self.update(*args, 'sent')
    def ambiguous(self, *args): self.update(*args, 'ambiguous')


class MockClient:
    def __init__(self, scope):
        self.scope, self.files, self.calls = scope, {}, []
    def put_private(self, name, data, mime):
        self.calls.append(('put', name)); self.files[name] = data
    def read_private(self, name, max_bytes):
        self.calls.append(('get', name)); return self.files[name]
    def post(self, message, **fields):
        self.calls.append(('post', message, fields)); return {'message_id': 7}


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=SCRATCH, prefix='artifact-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'exports'
        self.root.mkdir()
        self.scope = Scope('caller', 'room', 'owner', 'job')
        self.client = MockClient(self.scope)
        self.ledger = TestLedger(str(Path(self.temp.name) / 'ledger.sqlite'))
        self.grants = [Grant('caller', 'room', 'owner', str(self.root))]
        self.publisher = ArtifactPublisher(self.grants, self.client, self.ledger)
    def file(self, name='export.docx', data=None):
        path = self.root / name
        path.write_bytes(docx() if data is None else data)
        return path
    def publish(self, *paths, key='delivery'):
        return self.publisher.publish('Done\n' + '\n'.join('MEDIA: ' + str(p) for p in paths), self.scope, key)
    def test_operator_grants_validate_roots_and_identity(self):
        for root in ('relative', '/', '/exports/../other', '/exports//nested', '/exports\\nested'):
            with self.subTest(root=root), self.assertRaises(ArtifactError):
                Grant('caller', 'room', 'owner', root)
        with self.assertRaises(ArtifactError):
            Grant('', 'room', 'owner', str(self.root))

    def test_docx_private_success_and_no_path_disclosure(self):
        path = self.file()
        result = self.publish(path)
        self.assertEqual(result['state'], 'sent')
        self.assertEqual([c[0] for c in self.client.calls], ['put', 'get', 'post'])
        self.assertNotIn(str(self.root), self.client.calls[-1][1])
    def test_all_prevalidated_before_any_upload(self):
        with self.assertRaises(ArtifactError):
            self.publish(self.file(), self.file('bad.docx', b'bad zip'))
        self.assertEqual(self.client.calls, [])
    def test_foreign_root(self):
        foreign = Path(self.temp.name) / 'foreign.docx'; foreign.write_bytes(docx())
        with self.assertRaises(ArtifactError): self.publish(foreign)
    def test_foreign_actor(self):
        self.publisher.grants = [Grant('other', 'room', 'owner', str(self.root))]
        with self.assertRaises(ArtifactError): self.publish(self.file())
    def test_foreign_room(self):
        self.publisher.grants = [Grant('caller', 'other', 'owner', str(self.root))]
        with self.assertRaises(ArtifactError): self.publish(self.file())
    def test_foreign_owner(self):
        self.publisher.grants = [Grant('caller', 'room', 'other', str(self.root))]
        with self.assertRaises(ArtifactError): self.publish(self.file())
    def test_client_scope_pinned(self):
        self.client.scope = Scope('caller', 'other', 'owner', 'job')
        with self.assertRaises(ArtifactError): self.publish(self.file())
    def test_traversal_denied(self):
        with self.assertRaises(ArtifactError): self.publish(str(self.root) + '/../outside.docx')
    def test_symlink_file(self):
        source = self.file(); link = self.root / 'link.docx'; link.symlink_to(source)
        with self.assertRaises(ArtifactError): self.publish(link)
    def test_symlink_directory(self):
        link = self.root / 'link'; link.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ArtifactError): self.publish(link / self.file().name)
    def test_hardlink(self):
        source = self.file(); os.link(source, self.root / 'hard.docx')
        with self.assertRaises(ArtifactError): self.publish(source)
    def test_fifo_nonblocking(self):
        fifo = self.root / 'special.docx'; os.mkfifo(fifo)
        with self.assertRaises(ArtifactError): self.publish(fifo)
    def test_race_snapshot_detected(self):
        path = self.file()
        original = os.fstat
        calls = [0]
        def changed(fd):
            result = original(fd); calls[0] += 1
            if calls[0] == 2:
                path.write_bytes(b'changed')
                return original(fd)
            return result
        with mock.patch('nextcloud_talk_hermes_bridge.artifacts.os.fstat', side_effect=changed):
            with self.assertRaisesRegex(ArtifactError, 'file_changed'):
                _snapshot(str(path), str(self.root), 10000)
    def test_validated_bytes_not_later_path(self):
        path = self.file(); expected = path.read_bytes()
        put = self.client.put_private
        def mutate(name, data, mime):
            path.write_bytes(b'changed after validation'); put(name, data, mime)
        self.client.put_private = mutate
        self.publish(path)
        self.assertEqual(next(iter(self.client.files.values())), expected)
    def test_size(self):
        self.publisher.limits = Limits(max_bytes=5)
        with self.assertRaises(ArtifactError): self.publish(self.file())
    def test_file_count(self):
        self.publisher.limits = Limits(max_files=1)
        path = self.file()
        with self.assertRaises(ArtifactError): self.publish(path, path)
        self.assertEqual(self.client.calls, [])
    def test_zipbomb(self):
        data = docx({'word/big.xml': '<x>' + 'A' * 100000 + '</x>'})
        with self.assertRaisesRegex(ArtifactError, 'package_denied'):
            self.publish(self.file(data=data))
    def test_dtd_and_xxe(self):
        data = docx({'word/document.xml': '<!DOCTYPE x [<!ENTITY f SYSTEM "file:///nonexistent">]><x>&f;</x>'})
        with self.assertRaisesRegex(ArtifactError, 'active_content_denied'):
            self.publish(self.file(data=data))
    def test_utf16_dtd(self):
        data = docx({'word/document.xml': '<!DOCTYPE x><x/>'.encode('utf-16')})
        with self.assertRaises(ArtifactError): self.publish(self.file(data=data))
    def test_macro(self):
        with self.assertRaises(ArtifactError): self.publish(self.file(data=docx({'word/vbaProject.bin': b'x'})))
    def test_external_relationship(self):
        with self.assertRaises(ArtifactError):
            self.publish(self.file(data=docx({'word/_rels/document.xml.rels': '<Relationships><Relationship TargetMode="External" Target="https://invalid.example/"/></Relationships>'})))
    def test_zip_traversal(self):
        with self.assertRaises(ArtifactError): self.publish(self.file(data=docx({'../escape': b'x'})))
    def test_sanitized_filename(self):
        result = self.publish(self.file('unsafe ; @ name.docx'))
        self.assertRegex(result['files'][0], r'^[A-Za-z0-9_.-]+$')
    def test_configurable_marker(self):
        self.publisher.marker = 'EXPORT:'
        path = self.file()
        result = self.publisher.publish('EXPORT: ' + str(path), self.scope, 'a')
        self.assertEqual(len(result['files']), 1)
    def test_malformed_marker(self):
        with self.assertRaises(ArtifactError): self.publisher.prepare('MEDIA: relative.docx', self.scope)
    def test_type_mismatch(self):
        with self.assertRaises(ArtifactError): self.publish(self.file('fake.wav', b'%PDF-1.0'))
    def test_audio_success(self):
        self.publish(self.file('voice.wav', wav()))
        self.assertTrue(next(iter(self.client.files.values())).startswith(b'RIFF'))
    def test_audio_truncation(self):
        with self.assertRaises(ArtifactError): self.publish(self.file('voice.wav', wav()[:-12]))
    def test_image_success(self):
        try: from PIL import Image
        except ImportError: self.skipTest('optional Pillow unavailable')
        output = io.BytesIO(); Image.new('RGB', (3, 3), 'red').save(output, format='PNG')
        self.publish(self.file('image.png', output.getvalue()))
    def test_image_decoder_absent(self):
        with mock.patch.dict('sys.modules', {'PIL': None}):
            with self.assertRaisesRegex(ArtifactError, 'decoder_unavailable'):
                self.publish(self.file('image.png', b'png'))
    def test_pdf_decoder_absent(self):
        with mock.patch.dict('sys.modules', {'pypdf': None}):
            with self.assertRaisesRegex(ArtifactError, 'decoder_unavailable'):
                self.publish(self.file('export.pdf', b'%PDF-1.4\n%%EOF'))
    def test_pdf_success_if_decoder_available(self):
        try: from pypdf import PdfWriter
        except ImportError: self.skipTest('optional pypdf unavailable')
        output = io.BytesIO(); writer = PdfWriter(); writer.add_blank_page(width=100, height=100); writer.write(output)
        self.publish(self.file('export.pdf', output.getvalue()))
    def test_pdf_active_content(self):
        try: from pypdf import PdfWriter
        except ImportError: self.skipTest('optional pypdf unavailable')
        output = io.BytesIO(); writer = PdfWriter(); writer.add_blank_page(width=100, height=100); writer.write(output)
        data = output.getvalue().replace(b'/Type /Catalog', b'/Type /Catalog /OpenAction << /S /JavaScript /JS (fixture) >>')
        with self.assertRaises(ArtifactError): self.publish(self.file('export.pdf', data))
    def test_readback_failure_no_post_no_retry(self):
        path = self.file(); self.client.read_private = lambda *args: b'wrong'
        with self.assertRaisesRegex(ArtifactError, 'readback_mismatch'): self.publish(path)
        self.assertEqual([c[0] for c in self.client.calls], ['put'])
        with self.assertRaisesRegex(ArtifactError, 'needs_review'): self.publish(path)
        self.assertEqual(len(self.client.calls), 1)
    def test_sent_idempotency_across_restart(self):
        path = self.file(); self.publish(path)
        self.publisher.ledger = TestLedger(self.ledger.path)
        result = self.publish(path)
        self.assertTrue(result['duplicate']); self.assertEqual(len(self.client.calls), 3)
    def test_digest_conflict(self):
        path = self.file(); self.publish(path); path.write_bytes(docx({'word/extra.xml': '<x/>'}))
        with self.assertRaisesRegex(ArtifactError, 'conflict'): self.publish(path)
    def test_post_ambiguity_no_retry(self):
        path = self.file()
        def fail(*args, **kwargs): raise TimeoutError()
        self.client.post = fail
        with self.assertRaises(TimeoutError): self.publish(path)
        with self.assertRaisesRegex(ArtifactError, 'needs_review'): self.publish(path)
    def test_no_receipt_never_marks_sent(self):
        path = self.file(); self.client.post = lambda *args, **kwargs: None
        with self.assertRaisesRegex(ArtifactError, 'receipt_unconfirmed'): self.publish(path)
        with self.assertRaisesRegex(ArtifactError, 'needs_review'): self.publish(path)
    def test_invalid_fields_before_upload(self):
        path = self.file()
        with self.assertRaisesRegex(ArtifactError, 'fields_invalid'):
            self.publisher.publish('MEDIA: ' + str(path), self.scope, 'key', room='foreign')
        self.assertEqual(self.client.calls, [])
    def test_pending_crash_blocks_retry(self):
        path = self.file(); self.ledger.reserve = lambda *args: 'pending'
        with self.assertRaisesRegex(ArtifactError, 'needs_review'): self.publish(path)
        self.assertEqual(self.client.calls, [])


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.requests, self.files = [], {}
        self.mode = 'json'
        self.post_body = None
        test = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def handle_request(self):
                data = self.rfile.read(int(self.headers.get('Content-Length', '0')))
                test.requests.append((self.command, self.path, dict(self.headers), data))
                if test.mode == 'redirect':
                    self.send_response(302); self.send_header('Location', '/leak'); self.end_headers(); return
                if test.mode == 'error':
                    self.send_response(403); self.end_headers(); self.wfile.write(b'PRIVATE SECRET'); return
                if self.command == 'PUT':
                    test.files[self.path] = data; status, body = 201, b''
                elif self.command == 'GET':
                    status, body = 200, test.files[self.path]
                else:
                    body = (b'<ocs><meta><status>ok</status><statuscode>100</statuscode></meta><data><id>42</id></data></ocs>'
                            if test.mode == 'xml' else b'{"ocs":{"meta":{"status":"ok","statuscode":100},"data":{"id":42}}}')
                    status = 201
                    if test.post_body is not None:
                        body = test.post_body
                self.send_response(status); self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
            do_PUT = do_GET = do_POST = handle_request
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True); thread.start()
        self.addCleanup(lambda: (self.server.shutdown(), self.server.server_close(), thread.join()))
        self.url = 'http://127.0.0.1:' + str(self.server.server_port)
        self.scope = Scope('caller', 'room', 'owner', 'job')
        self.client = PrivateTalkClient(self.url, self.scope, owner_username='owner', owner_password='fixture-password',
                                        bot_secret='fixture-bot-secret', allow_loopback_http=True, timeout=2)
    def test_real_loopback_put_read_post_signature_fields(self):
        self.client.put_private('safe.docx', b'fixture', 'application/octet-stream')
        self.assertEqual(self.client.read_private('safe.docx', 100), b'fixture')
        result = self.client.post('Message', reply_to=8, silent=True, reference_id='ref')
        self.assertEqual(result['message_id'], 42)
        method, path, headers, body = self.requests[-1]
        fields = urllib.parse.parse_qs(body.decode())
        self.assertEqual(fields, {'message': ['Message'], 'replyTo': ['8'], 'silent': ['true'], 'referenceId': ['ref']})
        lower = {k.lower(): v for k, v in headers.items()}
        signature = hmac.new(b'fixture-bot-secret', (lower['x-nextcloud-talk-bot-random'] + 'Message').encode(), hashlib.sha256).hexdigest()
        self.assertEqual(lower['x-nextcloud-talk-bot-signature'], signature)
        self.assertNotIn('authorization', lower)
        self.assertEqual(self.requests[0][2]['Authorization'], 'Basic ' + base64.b64encode(b'owner:fixture-password').decode())
    def test_complete_publisher_over_loopback(self):
        with tempfile.TemporaryDirectory(dir=SCRATCH) as folder:
            root = Path(folder); source = root / 'fixture.docx'; source.write_bytes(docx())
            ledger = TestLedger(str(root / 'ledger.sqlite'))
            publisher = ArtifactPublisher([Grant('caller', 'room', 'owner', str(root))], self.client, ledger)
            result = publisher.publish('Complete\nMEDIA: ' + str(source), self.scope, 'loopback-delivery')
            self.assertEqual(result['receipt']['message_id'], 42)
            self.assertEqual([r[0] for r in self.requests], ['PUT', 'GET', 'POST'])
    def test_explicit_timeout_and_no_retry(self):
        with mock.patch.object(self.client._opener, 'open', side_effect=TimeoutError()) as opened:
            with self.assertRaisesRegex(TransportError, 'unconfirmed'): self.client.post('Message')
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(opened.call_args.kwargs['timeout'], 2)
    def test_xml_response_and_thread_fields(self):
        self.mode = 'xml'
        self.assertEqual(self.client.post('Message', thread_id=9)['message_id'], 42)
        self.assertEqual(urllib.parse.parse_qs(self.requests[-1][3].decode())['threadId'], ['9'])
        self.client.post('Message', thread_title='Title')
        self.assertIn(b'threadTitle=Title', self.requests[-1][3])
    def test_redirect_no_follow_no_auth_leak(self):
        self.mode = 'redirect'
        with self.assertRaises(TransportError) as caught: self.client.put_private('safe', b'x', 'text/plain')
        self.assertEqual(caught.exception.status, 302); self.assertEqual(len(self.requests), 1)
    def test_source_http_error_preserved_redacted(self):
        self.mode = 'error'
        with self.assertRaises(TransportError) as caught: self.client.post('Message')
        self.assertEqual(caught.exception.status, 403)
        self.assertNotIn('PRIVATE', str(caught.exception)); self.assertEqual(len(self.requests), 1)
    def test_bound_read(self):
        self.client.put_private('safe', b'123456', 'text/plain')
        with self.assertRaisesRegex(TransportError, 'size_denied'): self.client.read_private('safe', 2)
    def test_path_injection(self):
        with self.assertRaises(TransportError): self.client.read_private('../secret', 100)
        self.assertEqual(self.requests, [])
    def test_endpoint_fail_closed(self):
        for url in ('http://invalid.example', 'https://user:pass@invalid.example', 'https://invalid.example/#x', 'https://invalid.example/../x'):
            with self.subTest(url=url):
                with self.assertRaises(TransportError):
                    PrivateTalkClient(url, self.scope, owner_username='owner', owner_password='fixture', bot_secret='fixture')
    def test_owner_account_binding(self):
        with self.assertRaises(TransportError):
            PrivateTalkClient(self.url, self.scope, owner_username='foreign', owner_password='fixture', bot_secret='fixture', allow_loopback_http=True)
    def test_xml_xxe(self):
        with self.assertRaises(TransportError): parse_ocs(b'<!DOCTYPE x [<!ENTITY f SYSTEM "file:///nonexistent">]><ocs>&f;</ocs>')
    def test_xml_utf16_dtd(self):
        with self.assertRaises(TransportError): parse_ocs('<!DOCTYPE x><ocs/>'.encode('utf-16'))
    def test_malformed_http_201_receipts_never_confirm(self):
        bodies = [b'', b'{}', b'{"ocs":null}',
                  b'<ocs><data><id>42</id></data></ocs>',
                  b'<ocs><meta><status>ok</status><statuscode>100</statuscode></meta><data><id>1</id><id>2</id></data></ocs>',
                  b'{"ocs":{"meta":{"status":"ok","statuscode":100.9},"data":{"id":42}}}',
                  b'{"ocs":{"meta":{"status":"ok","statuscode":100},"data":{"id":1,"id":42}}}',
                  b'{"ocs":{"meta":{"status":"ok","statuscode":100},"data":{"nested":' + b'[' * 1100 + b'0' + b']' * 1100 + b'}}}']
        for value in (None, True, False, 0, -1, 1.5, '0001', ' 1', '+1', '\u00b2', '\u0661', '9' * 20, [], {}):
            bodies.append(json.dumps({'ocs': {'meta': {'status': 'ok', 'statuscode': 100},
                                              'data': {'id': value}}}).encode())
        for body in bodies:
            with self.subTest(body=body[:100]):
                self.post_body = body
                with self.assertRaises(TransportError):
                    self.client.post('Fixture message')
        self.assertEqual(len(self.requests), len(bodies))

    def test_json_duplicate_and_xml_missing_or_duplicate_meta_fail_closed(self):
        bodies = [b'{"ocs":{"meta":{"status":"ok","statuscode":100,"statuscode":200},"data":{"id":1}}}',
                  b'<ocs/>',
                  b'<ocs><meta/><meta/><data/></ocs>',
                  b'<ocs><meta><status>ok</status><statuscode>100</statuscode></meta><data/><data/></ocs>']
        for body in bodies:
            with self.subTest(body=body), self.assertRaises(TransportError):
                parse_ocs(body)

    def test_ocs_error_and_oversize(self):
        for data in (b'{"ocs":{"meta":{"status":"failure","statuscode":403}}}', b'x' * 65537, b'{}'):
            with self.assertRaises(TransportError): parse_ocs(data)


if __name__ == '__main__':
    unittest.main()
