"""Opt-in real-loader checks, without checkout-package preimports or re-registration.

TALK_NATIVE_GATEWAY_ACCEPTANCE=1 uses the prepared installed Hermes interpreter.
Each child runs the repository's supported source installer against a disposable
repository layout, then exposes that layout through Hermes' bundled-plugin path.
This reproduces the installer's actual platforms/<name> discovery convention;
no plugins.enabled writes or admission overrides are used. No live network calls.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


@pytest.mark.parametrize('scenario', ['discovery', 'factory', 'bootstrap'])
def test_normal_native_plugin_loading(tmp_path, scenario):
    if os.environ.get('TALK_NATIVE_GATEWAY_ACCEPTANCE') != '1':
        pytest.skip('opt in with TALK_NATIVE_GATEWAY_ACCEPTANCE=1 (installed Hermes required)')
    root = Path(__file__).resolve().parents[1]
    env = {
        'PATH': str(Path(sys.executable).parent) + ':/usr/bin:/bin',
        'LANG': 'C.UTF-8', 'PYTHONPATH': os.environ.get('PYTHONPATH', str(root)),
        'HOME': str(tmp_path / 'home'), 'HERMES_HOME': str(tmp_path / 'home' / 'test-profile'),
        'TMPDIR': str(tmp_path / 'tmp'), 'HERMES_INSTALL_STATE_DIR': str(tmp_path / 'pm'),
        'HERMES_RUNTIME_DIR': str(tmp_path / 'runtime'), 'HERMES_DISABLE_LAZY_INSTALLS': '1',
        'HERMES_PROFILE': 'default', 'NEXTCLOUD_TALK_ALLOWED_USERS': 'actor',
        'NO_PROXY': '127.0.0.1,localhost', 'TOKENIZERS_PARALLELISM': 'false',
    }
    for key in ('HOME', 'HERMES_HOME', 'TMPDIR', 'HERMES_INSTALL_STATE_DIR', 'HERMES_RUNTIME_DIR'):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    # Keep AF_UNIX paths short enough that core never falls back to /tmp.
    with tempfile.TemporaryDirectory(prefix='nl-', dir=os.environ.get('TMPDIR')) as runtime:
        env['XDG_RUNTIME_DIR'] = runtime
        child = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker', scenario],
                               cwd=root, env=env, text=True, capture_output=True, timeout=120, check=False)
    (tmp_path / 'loading.stdout').write_text(child.stdout)
    (tmp_path / 'loading.stderr').write_text(child.stderr)
    assert child.returncode == 0, child.stdout + '\n' + child.stderr
    assert 'NORMAL_NATIVE_PLUGIN_' + scenario.upper() + '_CONFIRMED' in child.stdout


def _worker(scenario):
    import asyncio
    import http.client
    import json
    import logging
    import signal
    import socket
    import time

    logging.basicConfig(level=logging.INFO)
    home = Path(os.environ['HERMES_HOME'])
    assert home.is_relative_to(Path(os.environ['HOME']))
    assert 'hermes_plugins' not in sys.modules

    # Use the shipped installer, not hand-built plugin/module/registry objects.
    from nextcloud_talk_hermes_bridge.hermes_cron_install import install
    layout = home.parent / 'source-install-target'
    (layout / 'cron').mkdir(parents=True)
    (layout / 'cron' / 'scheduler.py').write_text('# disposable installer target\n')
    target = install(layout)
    assert target == layout / 'plugins' / 'platforms' / 'nextcloud_talk'
    assert (target / 'native_adapter.py').is_file()
    os.environ['HERMES_BUNDLED_PLUGINS'] = str(layout / 'plugins')
    assert 'hermes_plugins' not in sys.modules

    # Hard fail rather than silently reaching a paid provider, live Talk, or CLI.
    def audit(event, args):
        if event == 'socket.connect':
            address = args[1]
            if isinstance(address, tuple) and address[0] not in ('127.0.0.1', '::1', 'localhost'):
                raise AssertionError('nonloopback network forbidden by loading test')
        if event == 'subprocess.Popen' and (Path(str(args[0])).name.startswith('hermes') or 'hermes_cli' in str(args[1])):
            raise AssertionError('Hermes CLI subprocess forbidden by native loading test')
    sys.addaudithook(audit)

    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    native = {
        'TALK_BOT_SECRET': 'loading-test-secret', 'NEXTCLOUD_URL': 'http://127.0.0.1:9',
        'NEXTCLOUD_USER': 'fixture-owner', 'NEXTCLOUD_PASSWORD': 'fixture-password',
        'TALK_BRIDGE_STATE_DIR': str(home / 'talk-state'), 'HERMES_PROFILE': 'default',
        'TALK_ALLOWED_ROOMS': 'room', 'TALK_AUTHORIZED_USERS': 'actor',
        'TALK_WORKERS': '1', 'TALK_NATIVE_LISTEN_PORT': str(port),
        'TALK_NATIVE_COMPLETION_TIMEOUT': '10', 'TALK_NATIVE_DRAIN_TIMEOUT': '2',
        'TALK_NATIVE_ALLOW_LOOPBACK_HTTP': '1', 'HERMES_TOOLSETS': '',
    }
    config = {
        'model': {'provider': 'custom', 'default': 'fixture-model',
                  'base_url': 'http://127.0.0.1:9/v1', 'api_key': 'fixture-not-real', 'context_length': 128000},
        'memory': {'memory_enabled': False, 'user_profile_enabled': False},
        'auxiliary': {'title_generation': {'enabled': False}},
        'gateway': {'standalone': True, 'multiplex_profiles': False},
        'terminal': {'backend': 'local', 'cwd': str(home)},
        'toolsets': {'nextcloud_talk': []}, 'compression': {'enabled': False},
    }
    (home / 'config.yaml').write_text(json.dumps(config))
    (home / '.env').write_text('NEXTCLOUD_TALK_ALLOWED_USERS=actor\n')
    from hermes_cli.plugins import discover_plugins, get_plugin_manager
    discover_plugins()
    manager = get_plugin_manager()
    records = [x for x in manager.list_plugins() if x['name'] == 'nextcloud_talk-platform']
    assert len(records) == 1, records
    assert records[0]['version'] == '1.1.5' and records[0]['source'] == 'bundled', records
    from gateway.platform_registry import platform_registry
    entry = platform_registry.get('nextcloud_talk')
    assert entry is not None and entry.trusted_inbound is False
    module = sys.modules[entry.adapter_factory.__module__]
    assert Path(module.__file__).resolve().is_relative_to(target.resolve()), module.__file__
    assert module.__package__.startswith('hermes_plugins.platforms__nextcloud_talk'), module.__package__
    assert not any(name == 'hermes_plugins.nextcloud_talk' or name.startswith('hermes_plugins.nextcloud_talk.')
                   for name in sys.modules), 'canonical-package preimport would hide namespace regression'
    print('LOADED_SOURCE', module.__file__, 'PACKAGE', module.__package__, flush=True)
    from gateway.config import GatewayConfig, Platform, PlatformConfig, StreamingConfig
    pconfig = PlatformConfig(enabled=True, extra={'mode': 'native', 'native': native})
    if scenario == 'factory':
        # This is the unmodified factory returned by normal discovery.
        valid = entry.validate_config(pconfig)
        print('NORMAL_NATIVE_VALIDATION', valid, flush=True)
        adapter = entry.adapter_factory(pconfig)  # retain exact import exception on failure
        assert valid, 'normal-loader native validation rejected valid config'
        assert adapter.__class__.__name__ == 'NextcloudTalkAdapter'
        assert adapter.__class__.__module__ == module.__package__ + '.native_adapter'
        assert not (home / 'talk-state').exists(), 'factory must be passive'
    elif scenario == 'bootstrap':
        from gateway.run import start_gateway
        from hermes_cli.gateway_runtime_discovery import DiscoveryError, query_identify
        gateway_config = GatewayConfig(platforms={Platform('nextcloud_talk'): pconfig},
                                       multiplex_profiles=False, streaming=StreamingConfig(enabled=False))

        def listener_up():
            try:
                connection = http.client.HTTPConnection('127.0.0.1', port, timeout=.3)
                connection.request('GET', '/hook')
                response = connection.getresponse()
                status = response.status
                response.read()
                connection.close()
                return status == 501  # handler deliberately has only POST; no model/Talk requests
            except OSError:
                return False

        async def run():
            task = asyncio.create_task(start_gateway(gateway_config, verbosity=1))
            deadline = time.monotonic() + 45
            try:
                while time.monotonic() < deadline:
                    if task.done():
                        raise AssertionError('public gateway exited before native listener ready: ' + str(task.result()))
                    if await asyncio.to_thread(listener_up):
                        try:
                            identity = await asyncio.to_thread(query_identify, home, timeout=.5)
                        except (OSError, DiscoveryError):
                            identity = {}
                        if identity.get('state') == 'ready':
                            assert identity.get('pid') == os.getpid(), identity
                            assert 'durable-admission-v1' in identity.get('capabilities', []), identity
                            print('PUBLIC_BOOTSTRAP_READY', json.dumps(identity), flush=True)
                            break
                    await asyncio.sleep(.05)
                else:
                    raise AssertionError('public gateway never connected the native adapter')
                assert (home / 'talk-state').is_dir()
                print('PUBLIC_BOOTSTRAP_NATIVE_LISTENER_READY', flush=True)
            finally:
                if not task.done():
                    os.kill(os.getpid(), signal.SIGINT)  # public planned-stop path, exits cleanly
                await asyncio.wait_for(task, timeout=30)
            assert not await asyncio.to_thread(listener_up), 'native listener survived public shutdown'
        asyncio.run(run())
    print('NORMAL_NATIVE_PLUGIN_' + scenario.upper() + '_CONFIRMED', flush=True)


if __name__ == '__main__' and sys.argv[1:2] == ['--worker']:
    _worker(sys.argv[2])
