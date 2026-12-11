"""Actual runtime + durable queue; transports are fixtures, never a live account."""
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from nextcloud_talk_hermes_bridge.artifacts import Grant
from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime
from nextcloud_talk_hermes_bridge.talk_client import PrivateTalkClient
from tests.test_artifacts_v2 import MockClient, docx


class RuntimeArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ['TMPDIR'])
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'exports'
        self.root.mkdir()
        self.source = self.root / 'fixture.docx'
        self.source.write_bytes(docx())
        self.message = 'Complete\nMEDIA: ' + str(self.source)
        self.env = {'TALK_BRIDGE_STATE_DIR': str(Path(self.temp.name) / 'state'),
                    'TALK_POLICY_MODE': 'secure', 'TALK_ALLOWED_ROOMS': 'room,other-room',
                    'TALK_AUTHORIZED_USERS': 'caller,other-caller', 'HERMES_PROFILE': 'fixture',
                    'HERMES_TOOLSETS': 'web'}
        self.adapter = mock.Mock()
        self.adapter.HERMES_PROFILE = 'fixture'
        self.adapter.APP_ID = 'fixture'
        self.adapter.deliver.return_value = {'ok': True}
        self.clients = []
        self.grants = (Grant('caller', 'room', 'owner', str(self.root)),)
        self.factory = mock.Mock(side_effect=self.make_client)
        self.runtime = self.new_runtime()
        self.event = {'token': 'room', 'actor_id': 'users/caller', 'actor_user_id': 'caller',
                      'actor_identity': 'caller', 'message_id': 1, 'message': 'request'}
        accepted = self.runtime.accept(self.event, b'authenticated fixture')
        self.job = self.runtime.queue.get(accepted['job_id'])
        self.cancel = threading.Event()
        self.results = []
        self.adapter.handle.side_effect = lambda event: self.results.append(
            self.runtime.deliver(event['token'], self.message, delivery_id='fixture-result',
                                 reply_to=1, reference_id='fixture-reference'))

    def new_runtime(self, **overrides):
        options = dict(env=self.env, start_workers=False, artifact_grants=self.grants,
                       artifact_client_factory=self.factory)
        options.update(overrides)
        runtime = BridgeRuntime(self.adapter, **options)
        self.addCleanup(runtime.close)
        return runtime

    def make_client(self, scope):
        # Factory itself must run after a committed queue reservation.
        with self.runtime.queue.db.transaction() as connection:
            rows = connection.execute("SELECT * FROM deliveries WHERE state='pending'").fetchall()
            self.assertEqual(len(rows), 1)
        client = MockClient(scope)
        self.clients.append(client)
        return client

    def run_delivery(self):
        self.runtime._execute(self.job, self.cancel)
        return self.results[-1]

    def test_actual_runtime_success_records_sanitized_context_and_scope(self):
        result = self.run_delivery()
        self.assertTrue(result['ok'])
        self.assertTrue(result['context_synced'])
        self.assertEqual([call[0] for call in self.clients[0].calls], ['put', 'get', 'post'])
        self.assertEqual(self.clients[0].scope.actor_id, 'caller')
        self.assertEqual(self.clients[0].scope.owner_id, 'owner')
        self.assertEqual(self.clients[0].calls[-1][2], {'reply_to': 1, 'reference_id': 'fixture-reference'})
        recorded = self.adapter.record_delivery.call_args.args[1]
        self.assertNotIn(str(self.root), recorded)
        self.assertIn('Saved in your private Nextcloud Files', recorded)
        self.adapter.deliver.assert_not_called()

    def test_all_files_validated_before_factory_or_upload(self):
        bad = self.root / 'bad.docx'
        bad.write_bytes(b'not a package')
        self.message += '\nMEDIA: ' + str(bad)
        self.assertFalse(self.run_delivery()['ok'])
        self.factory.assert_not_called()
        self.adapter.record_delivery.assert_not_called()

    def test_owner_route_is_not_display_actor_or_caller_options(self):
        self.adapter.handle.side_effect = lambda event: self.results.append(
            self.runtime.deliver('room', self.message, actor='other-owner', owner_id='other-owner'))
        self.assertFalse(self.run_delivery()['ok'])
        self.factory.assert_not_called()

    def test_foreign_actor_grant_and_room_fail_closed(self):
        self.runtime.artifact_grants = (Grant('other-caller', 'room', 'owner', str(self.root)),)
        self.assertFalse(self.run_delivery()['ok'])
        self.runtime.artifact_grants = self.grants
        self.adapter.handle.side_effect = lambda event: self.results.append(
            self.runtime.deliver('other-room', self.message))
        self.assertFalse(self.run_delivery()['ok'])
        self.factory.assert_not_called()

    def test_ambiguous_owner_routing_denied(self):
        self.runtime.artifact_grants += (Grant('caller', 'room', 'other-owner', str(self.root)),)
        self.assertFalse(self.run_delivery()['ok'])
        self.factory.assert_not_called()

    def test_no_execution_context_cannot_supply_an_owner(self):
        result = self.runtime.deliver('room', self.message, actor='caller')
        self.assertFalse(result['ok'])
        self.factory.assert_not_called()
        self.adapter.deliver.assert_not_called()

    def test_missing_context_record_hook_denies_before_network(self):
        self.adapter.record_delivery = None
        self.assertFalse(self.run_delivery()['ok'])
        self.factory.assert_not_called()

    def test_cancelled_delivery_no_network(self):
        self.cancel.set()
        self.assertFalse(self.run_delivery()['ok'])
        self.factory.assert_not_called()

    def test_sent_duplicate_no_factory_upload_post_or_memory_replay(self):
        self.assertTrue(self.run_delivery()['ok'])
        retry = self.run_delivery()
        self.assertTrue(retry['ok'])
        self.assertTrue(retry['duplicate'])
        self.factory.assert_called_once()
        self.adapter.record_delivery.assert_called_once()
        self.assertEqual(len(self.clients[0].calls), 3)

    def test_malformed_post_receipt_and_restart_never_repeat(self):
        make_client = self.factory.side_effect
        def malformed(scope):
            client = make_client(scope)
            client.post = mock.Mock(return_value={'message_id': True})
            return client
        self.factory.side_effect = malformed
        self.assertFalse(self.run_delivery()['ok'])
        self.runtime.close()
        self.runtime = self.new_runtime()
        self.assertFalse(self.run_delivery()['ok'])
        self.factory.assert_called_once()
        self.clients[0].post.assert_called_once()
        self.adapter.record_delivery.assert_not_called()

    def test_real_loopback_runtime_malformed_201_fences_all_side_effects(self):
        calls, files = [], {}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def request(self):
                calls.append(self.command)
                data = self.rfile.read(int(self.headers.get('Content-Length', '0')))
                if self.command == 'PUT':
                    files[self.path] = data
                    status, body = 201, b''
                elif self.command == 'GET':
                    status, body = 200, files[self.path]
                else:
                    status, body = 201, b'{"ocs":{"meta":{"status":"ok","statuscode":100},"data":{}}}'
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_PUT = do_GET = do_POST = request
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join()))
        def factory(scope):
            # Assert the reservation in the same way as the mock-transport tests.
            self.make_client(scope)
            return PrivateTalkClient('http://127.0.0.1:' + str(server.server_port), scope,
                                     owner_username='owner', owner_password='fixture-password',
                                     bot_secret='fixture-secret', timeout=2, allow_loopback_http=True)
        self.factory.side_effect = factory
        self.assertFalse(self.run_delivery()['ok'])
        self.assertEqual(calls, ['PUT', 'GET', 'POST'])
        self.runtime.close()
        self.runtime = self.new_runtime()
        self.assertFalse(self.run_delivery()['ok'])
        self.assertEqual(calls, ['PUT', 'GET', 'POST'])
        self.factory.assert_called_once()
        self.adapter.record_delivery.assert_not_called()

    def test_failed_memory_sync_keeps_receipt_sent_and_never_reposts(self):
        self.adapter.record_delivery.side_effect = RuntimeError('fixture sync failure')
        first = self.run_delivery()
        self.assertTrue(first['ok'])
        self.assertFalse(first['context_synced'])
        self.assertTrue(self.run_delivery()['duplicate'])
        self.factory.assert_called_once()

    def test_pending_crash_reservation_blocks_before_factory(self):
        with mock.patch.object(self.runtime.queue, 'mark_delivery_sent', side_effect=KeyboardInterrupt()), \
             mock.patch.object(self.runtime.queue, 'mark_delivery_ambiguous', side_effect=RuntimeError('fixture')):
            with self.assertRaises(KeyboardInterrupt):
                self.run_delivery()
        with self.runtime.queue.db.transaction() as connection:
            states = [row['state'] for row in connection.execute('SELECT state FROM deliveries')]
        self.assertEqual(states, ['pending'])
        self.runtime.close()
        self.runtime = self.new_runtime()
        self.assertFalse(self.run_delivery()['ok'])
        self.factory.assert_called_once()

    def test_failed_reservation_cannot_construct_transport(self):
        with mock.patch.object(self.runtime.queue, 'reserve_delivery', side_effect=OSError('fixture')):
            self.assertFalse(self.run_delivery()['ok'])
        self.factory.assert_not_called()
        self.adapter.record_delivery.assert_not_called()

    def test_transport_factory_scope_mismatch_denied_before_upload(self):
        from nextcloud_talk_hermes_bridge.artifacts import Scope
        self.factory.side_effect = lambda scope: MockClient(Scope('other', 'room', 'owner', scope.job_id))
        self.assertFalse(self.run_delivery()['ok'])
        self.adapter.record_delivery.assert_not_called()

    def test_feature_disabled_retains_legacy_marker_text(self):
        self.runtime.artifact_grants = ()
        self.assertTrue(self.run_delivery()['ok'])
        self.factory.assert_not_called()
        self.adapter.deliver.assert_called_once()
        self.assertEqual(self.adapter.deliver.call_args.args[1], self.message)

    def test_text_only_retains_legacy_context_delivery(self):
        self.message = 'Plain text result'
        self.assertTrue(self.run_delivery()['ok'])
        self.adapter.deliver.assert_called_once()
        self.adapter.record_delivery.assert_not_called()
        self.factory.assert_not_called()

    def test_callback_hook_only_literal_true_consumes_event(self):
        self.adapter.resolve_callback.return_value = True
        accepted = self.runtime.accept(dict(self.event, message_id=2), b'callback fixture')
        self.assertEqual(accepted, {'accepted': True, 'control': True})
        self.assertEqual(len(self.runtime.queue.list()), 1)
        self.adapter.resolve_callback.return_value = mock.Mock()
        accepted = self.runtime.accept(dict(self.event, message_id=3), b'normal fixture')
        self.assertIn('job_id', accepted)

    def test_callback_hook_never_sees_unauthorized_events(self):
        self.adapter.resolve_callback.reset_mock()
        with self.assertRaises(PermissionError):
            self.runtime.accept(dict(self.event, actor_user_id='unauthorized',
                                     actor_identity='unauthorized', actor_id='users/unauthorized'), b'fixture')
        self.adapter.resolve_callback.assert_not_called()


if __name__ == '__main__':
    unittest.main()
