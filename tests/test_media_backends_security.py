"""Security regressions; network fixtures bind only ephemeral loopback ports."""
import contextlib
import http.server
import json
import os
from pathlib import Path
import shlex
import socket
import sys
import tempfile
import threading
import time
import shutil
import wave
import unittest
from unittest import mock

from nextcloud_talk_hermes_bridge import media_backend as io
from nextcloud_talk_hermes_bridge import talk_document_resolve as pdf
from nextcloud_talk_hermes_bridge import talk_media_resolve as image
from nextcloud_talk_hermes_bridge import talk_voice_transcribe as voice
from nextcloud_talk_hermes_bridge import nextcloud_ai_context as context


class DownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                cls.paths.append(self.path)
                if self.path.startswith('/slow'):
                    time.sleep(2)
                if self.path.startswith('/redirect'):
                    self.send_response(302)
                    self.send_header('Location', 'http://169.254.169.254/latest/meta-data/')
                    self.end_headers()
                    return
                self.send_response(200)
                if self.path.startswith('/oversized'):
                    self.send_header('Content-Length', '1000000')
                if self.path.startswith('/compressed'):
                    self.send_header('Content-Encoding', 'gzip')
                self.end_headers()
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    self.wfile.write(b'%PDF-1.4\nfixture' if self.path.startswith('/pdf') else b'abcdefghijk')
        cls.paths = []
        cls.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = 'http://127.0.0.1:' + str(cls.server.server_port)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = mock.patch.dict(os.environ, {'TALK_MEDIA_DOWNLOAD_ENABLED': '1',
            'TALK_MEDIA_ALLOW_PRIVATE_ORIGINS': '1', 'NEXTCLOUD_URL': self.origin}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def fetch(self, path='/ok', limit=100):
        return io.download_media(self.origin + path, self.tmp.name, '.image', limit)

    def test_default_off_no_dns(self):
        os.environ.pop('TALK_MEDIA_DOWNLOAD_ENABLED')
        with mock.patch.object(io, '_resolve_addresses') as dns:
            self.assertIsNone(self.fetch())
            dns.assert_not_called()

    def test_private_default_denied(self):
        os.environ.pop('TALK_MEDIA_ALLOW_PRIVATE_ORIGINS')
        self.assertIsNone(self.fetch())

    def test_success_unique_private_cache_and_signed_query(self):
        first = self.fetch('/ok?token=not-logged')
        second = self.fetch('/ok?token=not-logged')
        self.assertEqual(first.read_bytes(), b'abcdefghijk')
        self.assertEqual(first.stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(first, second)
        self.assertNotIn('token', str(first))
        self.assertEqual(self.paths[-1], '/ok?token=not-logged')

    def test_byte_limits_length_and_compression(self):
        for path, limit in [('/ok', 10), ('/oversized', 100), ('/compressed', 100)]:
            with self.subTest(path=path):
                self.assertIsNone(self.fetch(path, limit))
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_redirect_not_followed(self):
        before = len(self.paths)
        self.assertIsNone(self.fetch('/redirect'))
        self.assertEqual(len(self.paths), before + 1)

    def test_origin_credentials_schemes_and_control_rejected_before_dns(self):
        bad = ['file:///etc/passwd', 'ftp://example.test/a', self.origin.replace('127.', 'localhost127.'),
               self.origin.replace('127.0.0.1', 'user:password@127.0.0.1'), self.origin + '/x\nHeader:a',
               self.origin + '/x#fragment', self.origin + '\\@evil.test/x', 'http://127.0.0.1:1/a']
        bad += ['http://127.0.0.1:0/a', 'http://127.0.0.1:99999/a']
        with mock.patch.object(io, '_resolve_addresses') as dns:
            for url in bad:
                self.assertIsNone(io.download_media(url, self.tmp.name, '.image', 100))
            dns.assert_not_called()

    def test_explicit_allowlist_replaces_default_and_rejects_wildcard(self):
        for origins in ['https://other.test', '*', self.origin + '/path']:
            os.environ['TALK_MEDIA_ALLOWED_ORIGINS'] = origins
            self.assertIsNone(self.fetch())
        os.environ['TALK_MEDIA_ALLOWED_ORIGINS'] = self.origin
        self.assertIsNotNone(self.fetch())

    def test_link_local_and_mixed_dns_rejected_even_private_opt_in(self):
        for addr in ['169.254.169.254', '0.0.0.0', '224.0.0.1', '::ffff:169.254.169.254']:
            with mock.patch.object(io, '_resolve_addresses', return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, '', (addr, 80))]):
                self.assertIsNone(self.fetch())
        os.environ.pop('TALK_MEDIA_ALLOW_PRIVATE_ORIGINS')
        with mock.patch.object(io, '_resolve_addresses', return_value=[(2, 1, 6, '', ('8.8.8.8', 80)), (2, 1, 6, '', ('127.0.0.1', 80))]):
            self.assertIsNone(self.fetch())

    def test_dns_pinned_single_resolution(self):
        original = io._resolve_addresses
        with mock.patch.object(io, '_resolve_addresses', wraps=original) as dns:
            self.assertIsNotNone(self.fetch())
            self.assertEqual(dns.call_count, 1)

    def test_dns_child_missing_timeout_and_output_are_fail_closed(self):
        for raw in [None, b'not json', b'[]']:
            with mock.patch.object(io, 'bounded_command', return_value=raw) as command:
                self.assertIsNone(self.fetch())
                self.assertLessEqual(command.call_args.kwargs['timeout'], 30)
                self.assertEqual(command.call_args.kwargs['limit'], 65536)

    def test_timeout_clamped_and_dns_failure_silent(self):
        os.environ['TALK_MEDIA_DOWNLOAD_TIMEOUT'] = 'garbage'
        self.assertEqual(io.env_int('TALK_MEDIA_DOWNLOAD_TIMEOUT', 30, 120), 30)
        os.environ['TALK_MEDIA_DOWNLOAD_TIMEOUT'] = '9999'
        self.assertEqual(io.env_int('TALK_MEDIA_DOWNLOAD_TIMEOUT', 30, 120), 120)
        with mock.patch.object(io, '_resolve_addresses', side_effect=OSError('secret URL')):
            self.assertIsNone(self.fetch())

    def test_total_response_deadline(self):
        os.environ['TALK_MEDIA_DOWNLOAD_TIMEOUT'] = '1'
        start = time.monotonic()
        self.assertIsNone(self.fetch('/slow'))
        self.assertLess(time.monotonic() - start, 1.8)

    def test_uploaded_pdf_trusted_download_path(self):
        os.environ['TALK_DOCUMENT_CACHE_DIR'] = self.tmp.name
        with mock.patch.object(pdf, 'resolve_user_file_path', return_value=None), mock.patch.object(pdf, '_pdf_text', return_value='downloaded text'):
            self.assertIn('downloaded text', pdf.describe_talk_pdf_for_hermes({'file': {'link': self.origin + '/pdf'}}))

    def test_audio_and_image_use_shared_download_only_as_fallback(self):
        params = {'file': {'link': self.origin + '/ok'}}
        with mock.patch.object(voice, 'resolve_user_file_path', return_value=None), mock.patch.object(voice, '_transcribe_file', return_value='heard') as transcribe:
            os.environ['TALK_MEDIA_CACHE_DIR'] = self.tmp.name
            self.assertEqual(voice.transcribe_from_talk_params(params), 'heard')
            self.assertEqual(transcribe.call_args.args[0].read_bytes(), b'abcdefghijk')
        with mock.patch.object(image, 'resolve_user_file_path', return_value=None), mock.patch.object(image, 'MEDIA_CACHE_DIR', Path(self.tmp.name)):
            self.assertIn('vision_analyze', image.describe_talk_image_for_vision(params))


class LocalAndCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'source'
        self.source.write_bytes(b'hello')

    def test_copy_limits_modes_symlinks_and_fifo(self):
        cache = self.root / 'cache'
        self.assertIsNone(io.copy_local(self.source, cache, '.pdf', 4))
        output = io.copy_local(self.source, cache, '.pdf', 5)
        self.assertEqual(output.read_bytes(), b'hello')
        self.assertEqual(output.stat().st_mode & 0o777, 0o600)
        link = self.root / 'link'
        link.symlink_to(self.source)
        self.assertIsNone(io.copy_local(link, cache, '.pdf', 100))
        fifo = self.root / 'pipe'
        os.mkfifo(fifo)
        self.assertIsNone(io.copy_local(fifo, cache, '.pdf', 100))
        linked_parent = self.root / 'linked-parent'
        linked_parent.symlink_to(cache, target_is_directory=True)
        self.assertIsNone(io.copy_local(linked_parent / output.name, cache, '.pdf', 100))

    def test_privileged_reader_code_is_itself_bounded_and_nofollow(self):
        cmd = [sys.executable, '-I', '-c', io._PRIVILEGED_READER, str(self.source)]
        self.assertEqual(io.bounded_command(cmd + ['5']), b'hello')
        self.assertIsNone(io.bounded_command(cmd + ['4']))
        link = self.root / 'symlink'
        link.symlink_to(self.source)
        self.assertIsNone(io.bounded_command([sys.executable, '-I', '-c', io._PRIVILEGED_READER, str(link), '100']))

    def test_privileged_missing_sudo_fails_soft(self):
        with mock.patch.object(io.os, 'open', side_effect=PermissionError), mock.patch.object(io, 'bounded_command', return_value=None) as command:
            self.assertIsNone(io.copy_local(self.source, self.root, '.pdf', 100, privileged=True))
            self.assertEqual(command.call_args.args[0][:3], ['sudo', '-n', 'python3'])

    def test_bounded_command_real_success_limits_timeout_and_missing(self):
        self.assertEqual(io.bounded_command([sys.executable, '-c', 'print("ok")']), b'ok\n')
        self.assertIsNone(io.bounded_command([sys.executable, '-c', 'print("x"*10000)'], limit=100))
        self.assertIsNone(io.bounded_command([sys.executable, '-c', 'import time; time.sleep(5)'], timeout=.05))
        self.assertIsNone(io.bounded_command([str(self.root / 'missing-tool')]))
        self.assertIsNone(io.bounded_command([sys.executable, '-c', 'raise SystemExit(1)']))

    def test_audio_decoder_cannot_follow_network_protocols_or_playlists(self):
        with mock.patch.object(voice, '_which_or_exists', return_value=True), mock.patch.object(voice, 'WHISPER_MODEL', str(self.source)), mock.patch.object(voice, '_copy_to_readable', return_value=self.source), mock.patch.object(voice, '_run') as run:
            run.return_value.returncode = 1
            self.assertEqual(voice._transcribe_file(self.source), '')
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index('-protocol_whitelist') + 1], 'file,pipe')
        self.assertNotIn('hls', argv[argv.index('-format_whitelist') + 1])
        self.assertNotIn('concat', argv[argv.index('-format_whitelist') + 1])

    @unittest.skipUnless(shutil.which('ffmpeg'), 'optional ffmpeg not installed')
    def test_real_ffmpeg_common_audio_conversion_with_restricted_demuxers(self):
        with wave.open(str(self.source), 'wb') as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(8000)
            stream.writeframes(b'\x00\x00' * 800)
        original_run = voice._run
        def run(cmd, timeout=30):
            if cmd[0] == sys.executable:
                return voice.subprocess.CompletedProcess(cmd, 0, 'test transcription', '')
            return original_run(cmd, timeout)
        with mock.patch.object(voice, 'FFMPEG_BIN', shutil.which('ffmpeg')), mock.patch.object(voice, 'WHISPER_BIN', sys.executable), mock.patch.object(voice, 'WHISPER_MODEL', str(self.source)), mock.patch.object(voice, '_copy_to_readable', return_value=self.source), mock.patch.object(voice, '_run', side_effect=run):
            self.assertEqual(voice._transcribe_file(self.source), 'test transcription')
        with wave.open(str(self.root / 'audio.wav'), 'rb') as stream:
            self.assertEqual(stream.getframerate(), 16000)

    def test_home_path_traversal_nonhome_and_symlink_defenses(self):
        files = self.root / 'alice' / 'files'
        files.mkdir(parents=True)
        (files / 'good.pdf').write_bytes(b'%PDF-fixture')
        (files / 'outside.pdf').symlink_to(self.source)
        with mock.patch.object(voice, 'NEXTCLOUD_DATA_ROOT', self.root):
            for user, path in [('../alice', 'files/good.pdf'), ('/alice', 'files/good.pdf'), ('alice', 'files/../secret'), ('alice', 'cache/secret'), ('alice', 'files/outside.pdf')]:
                self.assertIsNone(voice._safe_nc_path(user, path))
            for path in ['../source', '*.pdf', 'outside.pdf', 'x\x00y']:
                self.assertIsNone(voice.resolve_user_file_path(path, 'alice'))
            self.assertEqual(voice.resolve_user_file_path('good.pdf', 'alice'), files / 'good.pdf')
            (self.root / 'bob').symlink_to(self.root / 'alice')
            self.assertIsNone(voice._safe_nc_path('bob', 'files/good.pdf'))


class PdfTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        files = self.root / 'alice' / 'files'
        files.mkdir(parents=True)
        self.pdf = files / 'report.pdf'
        self.pdf.write_bytes(b'%PDF-1.4\nfixture')
        self.env = mock.patch.dict(os.environ, {'TALK_DOCUMENT_CACHE_DIR': str(self.root / 'cache')}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.patch = mock.patch.object(voice, 'NEXTCLOUD_DATA_ROOT', self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_uploaded_path_actor_text_and_character_bound(self):
        os.environ['TALK_DOCUMENT_MAX_TEXT_CHARS'] = '5'
        with mock.patch.object(pdf, 'bounded_command', return_value=b'hello world'):
            text = pdf.describe_talk_pdf_for_hermes({'file': {'path': 'report.pdf'}}, 'alice')
        self.assertIn('\nhello\n', text)
        self.assertIn('untrusted document', text)
        self.assertNotIn('hello world', text)

    def test_missing_pdftotext_still_describes_local_pdf(self):
        os.environ['TALK_PDFTOTEXT_BIN'] = str(self.root / 'missing')
        text = pdf.describe_talk_pdf_for_hermes({'file': {'path': 'report.pdf'}}, 'alice')
        self.assertIn('PDF text unavailable', text)

    def test_noactor_call_uses_configured_default(self):
        with mock.patch.object(voice, 'DEFAULT_NEXTCLOUD_USER', 'alice'), mock.patch.object(pdf, '_pdf_text', return_value='text'):
            self.assertIn('text', pdf.describe_talk_pdf_for_hermes({'file': {'path': 'report.pdf'}}))

    def test_bad_pdf_oversized_missing_and_traversal_are_empty(self):
        self.pdf.write_bytes(b'not a pdf')
        self.assertEqual(pdf.describe_talk_pdf_for_hermes({'file': {'path': 'report.pdf'}}, 'alice'), '')
        self.pdf.write_bytes(b'%PDF-fixture')
        os.environ['TALK_DOCUMENT_MAX_BYTES'] = '2'
        self.assertEqual(pdf.describe_talk_pdf_for_hermes({'file': {'path': 'report.pdf'}}, 'alice'), '')
        for params in [None, {}, {'file': {'path': '../report.pdf'}}]:
            self.assertEqual(pdf.describe_talk_pdf_for_hermes(params, 'alice'), '')

    def test_file_id_home_storage_actor_and_malicious_metadata(self):
        for row, actor, expected in [({'storage_id': 'home::alice', 'path': 'files/report.pdf'}, 'alice', self.pdf),
                                     ({'storage_id': 'local::/etc', 'path': 'passwd'}, '', None),
                                     ({'storage_id': 'home::../alice', 'path': 'files/report.pdf'}, '', None),
                                     ({'storage_id': 'home::alice', 'path': 'files/../../source'}, '', None),
                                     ({'storage_id': 'home::alice', 'path': 'files/report.pdf'}, 'bob', None)]:
            with mock.patch.object(pdf, 'bounded_command', return_value=json.dumps(row).encode()):
                self.assertEqual(pdf._resolve_file_id('123', actor), expected)
        with mock.patch.object(pdf, 'bounded_command') as command:
            self.assertIsNone(pdf._resolve_file_id('1; id'))
            command.assert_not_called()
        self.assertEqual(pdf._extract_file_id({'attachment': {'type': 'file', 'id': 42}}), '42')

    def test_file_id_container_missing_and_bad_json(self):
        for raw in [None, b'bad json', b'[]', b'{}']:
            with mock.patch.object(pdf, 'bounded_command', return_value=raw):
                self.assertIsNone(pdf._resolve_file_id('123'))

    def test_extractor_bounds_arguments_and_failure(self):
        with mock.patch.object(pdf, 'bounded_command', return_value=None) as command:
            self.assertEqual(pdf._pdf_text(self.pdf), '')
            self.assertIn('-l', command.call_args.args[0])
            self.assertEqual(command.call_args.kwargs['limit'], 1_000_000)
            self.assertEqual(command.call_args.kwargs['timeout'], 60)


    @unittest.skipUnless(shutil.which('pdftotext'), 'optional pdftotext not installed')
    def test_real_pdftotext_extracts_generated_pdf(self):
        objects = [b'<< /Type /Catalog /Pages 2 0 R >>',
                   b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                   b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
                   b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
        stream = b'BT /F1 12 Tf 72 720 Td (Reusable bridge PDF test) Tj ET'
        objects.append(b'<< /Length ' + str(len(stream)).encode() + b' >>\nstream\n' + stream + b'\nendstream')
        data = bytearray(b'%PDF-1.4\n')
        offsets = []
        for n, obj in enumerate(objects, 1):
            offsets.append(len(data))
            data.extend(str(n).encode() + b' 0 obj\n' + obj + b'\nendobj\n')
        xref = len(data)
        data.extend(b'xref\n0 6\n0000000000 65535 f \n')
        for offset in offsets:
            data.extend(f'{offset:010d} 00000 n \n'.encode())
        data.extend(f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n'.encode())
        self.pdf.write_bytes(data)
        self.assertIn('Reusable bridge PDF test', pdf.describe_talk_pdf_for_hermes({'file': {'path': 'report.pdf'}}, 'alice'))


class SshTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {'NEXTCLOUD_AI_CONTEXT': '1', 'NEXTCLOUD_AI_CONTEXT_MODE': 'ssh_files_search',
            'NEXTCLOUD_AI_CONTEXT_MIN_QUERY_CHARS': '1', 'NEXTCLOUD_AI_SSH_HOST': 'files.example.test',
            'NEXTCLOUD_AI_SSH_USER': 'search', 'NEXTCLOUD_AI_SSH_SEARCH_ROOTS': '["/srv/documents"]'}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_key_auth_metadata_only_limits_and_no_forwarding(self):
        raw = b'/srv/documents/manual.pdf\0/etc/passwd\0/srv/documents/../secret\0'
        with mock.patch.object(context, 'bounded_command', return_value=raw) as command:
            text = context.build_nextcloud_ai_context('find manual PDF')
        self.assertIn('manual.pdf', text)
        self.assertIn('metadata-only', text)
        self.assertNotIn('/etc/passwd', text)
        argv = command.call_args.args[0]
        self.assertIn('BatchMode=yes', argv)
        self.assertIn('StrictHostKeyChecking=yes', argv)
        self.assertIn('ForwardAgent=no', argv)
        self.assertIn('find -P', argv[-1])
        self.assertNotIn('cat ', argv[-1])
        self.assertEqual(command.call_args.kwargs['limit'], 65536)

    def test_password_child_environment_only(self):
        os.environ.update(NEXTCLOUD_AI_SSH_AUTH='password', NEXTCLOUD_AI_SSH_PASSWORD='sensitive')
        with mock.patch.object(context, 'bounded_command', return_value=b'') as command:
            self.assertEqual(context._ssh_file_search('manual'), [])
        argv = command.call_args.args[0]
        self.assertEqual(argv[:2], ['sshpass', '-e'])
        self.assertNotIn('sensitive', repr(argv))
        env = command.call_args.kwargs['env']
        self.assertEqual(env['SSHPASS'], 'sensitive')
        self.assertNotIn('NEXTCLOUD_AI_SSH_PASSWORD', env)
        self.assertNotIn('SSHPASS', os.environ)

    def test_root_and_query_shell_quoted(self):
        root = "/srv/a'; touch /tmp/not-executed; '"
        query = "x'; echo injected; '*?[x]"
        os.environ['NEXTCLOUD_AI_SSH_SEARCH_ROOTS'] = json.dumps([root])
        with mock.patch.object(context, 'bounded_command', return_value=b'') as command:
            context._ssh_file_search(query)
        tokens = shlex.split(command.call_args.args[0][-1])
        self.assertEqual(tokens[tokens.index('-P') + 1], root)
        self.assertIn('injected', tokens[tokens.index('-iname') + 1])
        self.assertNotIn('echo', tokens)

    def test_bad_configuration_no_command(self):
        for key, value in [('NEXTCLOUD_AI_SSH_HOST', '-oProxyCommand=evil'), ('NEXTCLOUD_AI_SSH_USER', 'bad user'),
                           ('NEXTCLOUD_AI_SSH_SEARCH_ROOTS', '["../private"]'), ('NEXTCLOUD_AI_SSH_SEARCH_ROOTS', '["/srv/../etc"]'),
                           ('NEXTCLOUD_AI_SSH_SEARCH_ROOTS', 'bad json'), ('NEXTCLOUD_AI_SSH_AUTH', 'bogus')]:
            with mock.patch.dict(os.environ, {key: value}), mock.patch.object(context, 'bounded_command') as command:
                self.assertEqual(context._ssh_file_search('manual'), [])
                command.assert_not_called()

    def test_real_metadata_command_literal_query_and_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "quoted root';$literal"
            root.mkdir()
            expected = root / 'manual*[x].pdf'
            expected.write_bytes(b'content must not be emitted')
            (root / 'manualA.pdf').write_bytes(b'not a literal match')
            os.environ['NEXTCLOUD_AI_SSH_SEARCH_ROOTS'] = json.dumps([str(root)])
            with mock.patch.object(context, 'bounded_command', return_value=b'') as command:
                context._ssh_file_search('manual*[x]')
            remote = command.call_args.args[0][-1]
            raw = io.bounded_command(['sh', '-c', remote], timeout=3)
            self.assertEqual(raw, str(expected).encode() + b'\0')

    def test_missing_tools_no_results_and_disabled_does_not_search(self):
        with mock.patch.object(io.subprocess, 'Popen', side_effect=FileNotFoundError):
            self.assertEqual(context.build_nextcloud_ai_context('find manual PDF'), '')
            os.environ.update(NEXTCLOUD_AI_SSH_AUTH='password', NEXTCLOUD_AI_SSH_PASSWORD='sensitive')
            self.assertEqual(context.build_nextcloud_ai_context('find manual PDF'), '')
        os.environ['NEXTCLOUD_AI_CONTEXT'] = '0'
        with mock.patch.object(context, '_ssh_file_search') as search:
            self.assertEqual(context.build_nextcloud_ai_context('find manual PDF'), '')
            search.assert_not_called()

    def test_result_count_and_path_visibility(self):
        os.environ.update(NEXTCLOUD_AI_CONTEXT_LIMIT='2', NEXTCLOUD_AI_CONTEXT_INCLUDE_PATHS='0')
        raw = b''.join(f'/srv/documents/{n}.pdf\0'.encode() for n in range(30))
        with mock.patch.object(context, 'bounded_command', return_value=raw):
            self.assertEqual(len(context._ssh_file_search('pdf')), 2)
            self.assertNotIn('/srv/documents', context.build_nextcloud_ai_context('find manuals PDF'))


if __name__ == '__main__':
    unittest.main()
