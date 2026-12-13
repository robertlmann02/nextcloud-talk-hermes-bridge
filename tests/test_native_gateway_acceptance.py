"""Opt-in installed-Hermes acceptance; never substitutes a message handler.

Run with TALK_NATIVE_GATEWAY_ACCEPTANCE=1 on the prepared Python 3.14 runtime.
The child gets a new HOME/HERMES_HOME and no inherited credentials. Only the
OpenAI-compatible model HTTP server and Nextcloud HTTP server are protocol
fixtures; GatewayRunner, canonical admission, AIAgent and transport are real.
This is NOT paid-provider or live-Nextcloud proof. A missing runtime is a failure
when opted in, not a skip. Child output is retained by pytest on failure.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize('with_terminal', [False, True])
def test_real_gateway_canonical_native_acceptance(tmp_path, with_terminal):
    if os.environ.get('TALK_NATIVE_GATEWAY_ACCEPTANCE') != '1':
        pytest.skip('opt in with TALK_NATIVE_GATEWAY_ACCEPTANCE=1 (installed Hermes required)')
    root = Path(__file__).resolve().parents[1]
    env = {
        'PATH': str(Path(sys.executable).parent) + ':/usr/bin:/bin',
        'LANG': 'C.UTF-8', 'PYTHONPATH': os.environ.get('PYTHONPATH', str(root)),
        'HOME': str(tmp_path / 'home'), 'HERMES_HOME': str(tmp_path / 'home' / 'test-profile'),
        'TMPDIR': str(tmp_path / 'tmp'), 'HERMES_INSTALL_STATE_DIR': str(tmp_path / 'pm'),
        'HERMES_RUNTIME_DIR': str(tmp_path / 'runtime'), 'HERMES_DISABLE_LAZY_INSTALLS': '1',
        'NEXTCLOUD_TALK_ALLOWED_USERS': 'actor', 'HERMES_PROFILE': 'default',
        'NO_PROXY': '127.0.0.1,localhost', 'TOKENIZERS_PARALLELISM': 'false',
    }
    for key in ('HOME', 'HERMES_HOME', 'TMPDIR', 'HERMES_INSTALL_STATE_DIR', 'HERMES_RUNTIME_DIR'):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker']
                            + (['--terminal-tool'] if with_terminal else []),
                            cwd=root, env=env, text=True, capture_output=True, timeout=150, check=False)
    (tmp_path / 'acceptance.stdout').write_text(result.stdout)
    (tmp_path / 'acceptance.stderr').write_text(result.stderr)
    assert result.returncode == 0, result.stdout + '\n' + result.stderr
    assert 'NATIVE_GATEWAY_ACCEPTANCE_CONFIRMED' in result.stdout


def _worker(with_terminal=False):
    import asyncio
    import dataclasses
    import hashlib
    import hmac
    import http.client
    import json
    import logging
    import sqlite3
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from types import SimpleNamespace
    from urllib.parse import parse_qs

    logging.basicConfig(level=logging.INFO)
    home = Path(os.environ['HERMES_HOME'])
    assert home.is_relative_to(Path(os.environ['HOME']))
    requests = {'model': [], 'talk': []}
    fixture_errors = []
    secret = 'acceptance-local-only-secret'

    class Fixture(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            if self.path.endswith('/chat/completions'):
                request = json.loads(body)
                requests['model'].append(request)
                result = {'id': 'chatcmpl-protocol-fixture', 'object': 'chat.completion',
                          'created': 1, 'model': 'fixture-model',
                          'choices': [{'index': 0, 'message': {'role': 'assistant',
                                       'content': 'fixture-model-confirmed'}, 'finish_reason': 'stop'}],
                          'usage': {'prompt_tokens': 10, 'completion_tokens': 3, 'total_tokens': 13}}
                if with_terminal and not any(item.get('role') == 'tool' for item in request['messages']):
                    assert any(item['function']['name'] == 'terminal' for item in request.get('tools', []))
                    result['choices'][0]['message'] = {'role':'assistant', 'content':None, 'tool_calls':[
                        {'id':'call-native-terminal', 'type':'function', 'function':{'name':'terminal',
                         'arguments':json.dumps({'command':"printf '%s' native-tool-proof", 'timeout':5})}}]}
                    result['choices'][0]['finish_reason'] = 'tool_calls'
            elif self.path.endswith('/ocs/v2.php/apps/spreed/api/v1/bot/room/message'):
                fields = parse_qs(body.decode())
                rnd = self.headers.get('X-Nextcloud-Talk-Bot-Random', '')
                expected = hmac.new(secret.encode(), (rnd + fields['message'][0]).encode(),
                                    hashlib.sha256).hexdigest()
                if not hmac.compare_digest(expected, self.headers.get('X-Nextcloud-Talk-Bot-Signature', '')):
                    fixture_errors.append('outbound HMAC mismatch')
                requests['talk'].append(fields)
                result = {'ocs': {'meta': {'status': 'ok', 'statuscode': 200},
                                  'data': {'id': 100 + len(requests['talk'])}}}
            else:
                fixture_errors.append('unexpected fixture path: ' + self.path)
                self.send_error(404)
                return
            if self.path.endswith('/chat/completions') and request.get('stream'):
                chunk = dict(result, object='chat.completion.chunk')
                chunk['choices'] = [{'index': 0, 'delta': result['choices'][0]['message'],
                                     'finish_reason': result['choices'][0]['finish_reason']}]
                for index, call in enumerate(chunk['choices'][0]['delta'].get('tool_calls', [])):
                    call['index'] = index
                data = ('data: ' + json.dumps(chunk) + '\n\ndata: [DONE]\n\n').encode()
                content_type = 'text/event-stream'
            else:
                data = json.dumps(result).encode()
                content_type = 'application/json'
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Fixture)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}'
    config = {'model': {'provider': 'custom', 'default': 'fixture-model',
                        'base_url': base + '/v1', 'api_key': 'fixture-not-a-real-key', 'context_length': 128000},
              'auxiliary': {'title_generation': {'enabled': False}},
              'agent': {'max_turns': 2}, 'compression': {'enabled': False},
              'memory': {'memory_enabled': False, 'user_profile_enabled': False},
              'gateway': {'standalone': True, 'multiplex_profiles': False},
              'terminal': {'backend': 'local', 'cwd': str(home)},
              'display': {'tool_progress': 'off'},
              'toolsets': {'nextcloud_talk': ['terminal'] if with_terminal else []}}
    # JSON is valid YAML; no production configuration is copied.
    (home / 'config.yaml').write_text(json.dumps(config))
    (home / '.env').write_text('NEXTCLOUD_TALK_ALLOWED_USERS=actor\n')

    # Import the checkout's Python distribution before core discovery reserves
    # its virtual hermes_plugins namespace for installed entrypoints.
    # isort: off
    from hermes_plugins.nextcloud_talk.adapter import register
    from gateway.config import GatewayConfig, HomeChannel, PlatformConfig, Platform, StreamingConfig
    from gateway.platform_registry import PlatformEntry, platform_registry
    from gateway.run import GatewayRunner
    from gateway.session_authority import initialize_session_authority
    from nextcloud_talk_hermes_bridge.native_transport import extract_text

    from hermes_cli.plugins import discover_plugins
    # isort: on
    discover_plugins()
    fields = {field.name for field in dataclasses.fields(PlatformEntry)}
    def register_platform(**values):
        platform_registry.register(PlatformEntry(**{k: v for k, v in values.items() if k in fields}),
                                   scope=platform_registry.current_scope_key())
    register(SimpleNamespace(register_platform=register_platform))
    assert not platform_registry.get('nextcloud_talk').trusted_inbound
    native = {'TALK_BOT_SECRET': secret, 'NEXTCLOUD_URL': base,
              'NEXTCLOUD_USER': 'fixture-owner', 'NEXTCLOUD_PASSWORD': 'fixture-password',
              'TALK_BRIDGE_STATE_DIR': str(home / 'talk-state'), 'HERMES_PROFILE': 'default',
              'TALK_ALLOWED_ROOMS': 'room', 'TALK_AUTHORIZED_USERS': 'actor',
              'TALK_WORKERS': '1', 'TALK_NATIVE_LISTEN_PORT': '0',
              'TALK_NATIVE_COMPLETION_TIMEOUT': '30', 'TALK_NATIVE_DRAIN_TIMEOUT': '3',
              'TALK_NATIVE_ALLOW_LOOPBACK_HTTP': '1', 'HERMES_TOOLSETS': 'terminal' if with_terminal else ''}
    pconfig = PlatformConfig(enabled=True, extra={'mode': 'native', 'native': native,
                                                 'group_allow_admin_from': ['actor']})
    platform = Platform('nextcloud_talk')
    pconfig.home_channel = HomeChannel(platform=platform, chat_id='room', name='Fixture')
    runner = GatewayRunner(GatewayConfig(platforms={platform: pconfig}, multiplex_profiles=False,
                                         streaming=StreamingConfig(enabled=False)))

    # Observe/deny CLI execution without replacing any gateway/engine method.
    spawns = []
    def audit(event, args):
        if event == 'subprocess.Popen':
            spawns.append(str(args[1]))
            executable = Path(str(args[0])).name
            if executable.startswith('hermes') or 'hermes_cli' in str(args[1]):
                raise AssertionError('native path attempted a Hermes CLI subprocess')
    sys.addaudithook(audit)

    def post(adapter, mid=7, actor='actor', valid=True, text=None):
        raw = json.dumps({'type': 'Create', 'actor': {'id': 'users/' + actor, 'name': 'Fixture actor'},
                          'object': {'id': mid, 'type': 'Note', 'content': text if text is not None else f'fixture-turn-{mid}'},
                          'target': {'id': 'room'}, 'internal': True,
                          'metadata': {'toolsets': ['terminal'], 'role_authorized': True}}).encode()
        random = 'acceptance-fixture-nonce'
        signature = hmac.new((secret if valid else 'wrong').encode(), random.encode() + raw,
                             hashlib.sha256).hexdigest()
        connection = http.client.HTTPConnection(*adapter.transport.address, timeout=5)
        connection.request('POST', '/hook', raw, {'Content-Type': 'application/json',
                           'X-Nextcloud-Talk-Random': random,
                           'X-Nextcloud-Talk-Signature': signature})
        response = connection.getresponse()
        result = response.status, json.loads(response.read())
        connection.close()
        return result

    def snapshot():
        with sqlite3.connect(home / 'state.db') as db:
            db.row_factory = sqlite3.Row
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            return {table: [dict(row) for row in db.execute('SELECT * FROM "' + table + '"')]
                    for table in tables if 'admission' in table or table in ('sessions', 'messages')}

    async def scenario():
        authority = await initialize_session_authority(runner, profile_id=str(home),
                                                        instance_id='isolated-talk-acceptance')
        assert runner.session_authority is authority
        adapter = runner._create_adapter(platform, pconfig)
        assert adapter is not None and adapter.gateway_runner is runner
        runner.adapters[platform] = adapter
        runner._wire_adapter_handlers(adapter)
        event = adapter.build_native_event(extract_text({'type': 'Create', 'actor': {'id': 'users/actor'},
                 'object': {'id': 7, 'type': 'Note', 'content': 'test'}, 'target': {'id': 'room'}}))
        assert event.source._transport_adapter_ref() is adapter
        assert event.source.profile is None
        assert adapter.toolsets_for_source(event.source) == (['terminal'] if with_terminal else [])
        conflicting_native = dict(native, HERMES_PROFILE='another-profile')
        conflicting = runner._create_adapter(platform, PlatformConfig(
            enabled=True, extra={'mode':'native', 'native':conflicting_native}))
        with pytest.raises(PermissionError, match='native_standalone_profile_conflict'):
            conflicting.build_native_event(extract_text({'type':'Create', 'actor':{'id':'users/actor'},
                 'object':{'id':9,'type':'Note','content':'test'}, 'target':{'id':'room'}}))
        assert not event.internal and not event.source.role_authorized and event.metadata == {}
        assert event.allow_gateway_control is False
        # Runner-created callback installs native provenance; never wrap/replace it.
        assert runner._is_user_authorized_for_source(event.source), 'real gateway rejects adapter source before native admission'
        await adapter.connect()
        try:
            assert (await asyncio.to_thread(post, adapter, valid=False))[0] == 401
            assert (await asyncio.to_thread(post, adapter, actor='other'))[0] == 403
            assert not adapter.transport.runtime.queue.list()
            for mid in (7, 8):
                status, accepted = await asyncio.to_thread(post, adapter, mid)
                assert status == 202, (status, accepted)
                deadline = time.monotonic() + 65
                while time.monotonic() < deadline:
                    row = adapter.transport.runtime.queue.get(accepted['job_id'])
                    if row['state'] in ('succeeded', 'failed', 'interrupted'):
                        break
                    await asyncio.sleep(.05)
                persisted = snapshot()
                (home / f'acceptance-state-{mid}.json').write_text(json.dumps(persisted, default=str, indent=2))
                assert row['state'] == 'succeeded', {'bridge_job': row, 'durable_native': persisted,
                                                     'fixture_requests': requests, 'fixture_errors': fixture_errors}
                assert len(requests['talk']) == mid - 6, requests['talk']
                assert requests['talk'][-1]['message'] == ['fixture-model-confirmed']
                assert requests['talk'][-1]['replyTo'] == [str(mid)]
                status, duplicate = await asyncio.to_thread(post, adapter, mid)
                assert status == 202 and duplicate['duplicate'] and duplicate['job_id'] == accepted['job_id']
                assert len(requests['talk']) == mid - 6, requests['talk']
            persisted = snapshot()
            admissions = [row for table, rows in persisted.items() if 'admission' in table
                          for row in rows if 'admission_id' in row and 'target_session_id' in row]
            assert len(admissions) == 2, persisted
            assert len({row['target_session_id'] for row in admissions}) == 1, admissions
            assert all(row['status'] == 'terminal' and row['outcome'] == 'completed' for row in admissions)
            assert len(persisted['sessions']) == 1
            assert persisted['sessions'][0]['tool_call_count'] == int(with_terminal)
            if with_terminal:
                actual_results = [json.loads(item['content']) for item in persisted['messages']
                                  if item['role'] == 'tool']
                assert any(item.get('exit_code') == 0 and item.get('output') == 'native-tool-proof'
                           for item in actual_results), actual_results
            assert len({row['admission_id'] for row in admissions}) == 2, admissions
            assert len(requests['model']) == 2 + int(with_terminal) and len(requests['talk']) == 2
            assert not fixture_errors, fixture_errors
            assert any('fixture-turn-7' in str(message) for message in requests['model'][-1]['messages'])
            assert any('fixture-turn-8' in str(message) for message in requests['model'][-1]['messages'])
            async def settled(job_id):
                deadline = time.monotonic() + 40
                while time.monotonic() < deadline:
                    row = adapter.transport.runtime.queue.get(job_id)
                    if row['state'] in ('succeeded', 'failed', 'interrupted'):
                        return row
                    await asyncio.sleep(.05)
                raise AssertionError('command/follow-up did not settle')
            for mid, text in ((9, '/status'), (10, '/model'), (11, '/new')):
                before = len(requests['talk'])
                code, accepted = await asyncio.to_thread(post, adapter, mid, text=text)
                assert code == 202, accepted
                row = await settled(accepted['job_id'])
                assert row['state'] == 'succeeded', row
                assert len(requests['talk']) == before + 1
                assert len(requests['model']) == 2 + int(with_terminal)
                code, duplicate = await asyncio.to_thread(post, adapter, mid, text=text)
                assert code == 202 and duplicate['duplicate']
                assert len(requests['talk']) == before + 1
            # /new requires native confirmation. A bare "yes" must remain an
            # ordinary model turn, not silently approve a protected callback.
            code, accepted = await asyncio.to_thread(post, adapter, 12, text='yes')
            assert code == 202
            row = await settled(accepted['job_id'])
            assert row['state'] == 'succeeded', row
            admissions_after = [item for rows in snapshot().values() for item in rows
                                if 'admission_id' in item and 'target_session_id' in item]
            assert len(admissions_after) == 3
            assert len({item['target_session_id'] for item in admissions_after}) == 1
            assert len(requests['model']) == 3 + int(with_terminal)
            assert 'fixture-turn-7' in json.dumps(requests['model'][-1]['messages'])
            assert (await asyncio.to_thread(post, adapter, 13, text='/approve once'))[0] == 400
            print('NATIVE_GATEWAY_ACCEPTANCE_CONFIRMED', json.dumps({'admissions': admissions,
                  'model_http_requests': len(requests['model']), 'talk_http_receipts': len(requests['talk']),
                  'subprocesses_observed': spawns}, default=str))
        finally:
            await adapter.disconnect()
            runner.session_store.close_all_db_handles()
            runner.close_all_session_db_handles()

    try:
        asyncio.run(scenario())
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


if __name__ == '__main__' and sys.argv[1:2] == ['--worker']:
    _worker(with_terminal='--terminal-tool' in sys.argv[2:])
