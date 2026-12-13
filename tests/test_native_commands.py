"""Transport policy and opt-in real installed-runner command dispatch tests.

The subprocess runner test exercises actual admission and slash access; it does
not claim end-to-end durable HTTP delivery (the integration owner wires that).
"""
from __future__ import annotations

import builtins
import dataclasses
import os
import subprocess
import sys
from pathlib import Path

import pytest

from nextcloud_talk_hermes_bridge.native_commands import classify_native_command


@pytest.fixture
def registry():
    return pytest.importorskip('hermes_cli.commands')


@pytest.mark.parametrize('text', ['hello', '', 'yes', '1', '@file:note /stop', 'text\n/yolo'])
def test_plain_text_never_enables_gateway_controls(text):
    policy = classify_native_command(text)
    assert policy.allowed and not policy.is_command and not policy.allow_gateway_control
    assert policy.canonical_name is policy.busy_policy is policy.reason is None


@pytest.mark.parametrize('text, canonical', [
    ('/help', 'help'), ('/commands 2', 'commands'), ('/status', 'status'),
    ('/profile', 'profile'), ('/usage', 'usage'), ('/new named', 'new'),
    ('/reset --yes', 'new'), ('/model provider/model --session', 'model'),
    ('/resume previous', 'resume'), ('/title Title with /slashes', 'title'),
    ('/compress --preview', 'compress'), ('/compact here 2', 'compress'),
    ('  /HeLP\nmore', 'help'), ('/ctx all', 'context'), ('/tasks', 'agents'),
])
def test_permitted_commands_use_installed_definitions(registry, text, canonical):
    definition = registry.resolve_command(canonical)
    assert definition is not None, 'installed Hermes command compatibility changed'
    policy = classify_native_command(text)
    assert policy.allowed and policy.is_command and policy.allow_gateway_control
    assert policy.canonical_name == definition.name
    assert policy.busy_policy == definition.busy_policy
    assert policy.reason is None
    assert not hasattr(policy, 'text')  # No replacement/rewritten command text.
    with pytest.raises(dataclasses.FrozenInstanceError):
        policy.allowed = False


@pytest.mark.parametrize('text', [
    '/yolo', '/YOLO off', '/restart', '/update', '/approvals manual',
    '/approve always', '/deny', '/stop', '/clarify yes', '/clarification 1',
    '/confirm abc', '/cancel', '/pause off', '/discard admission',
])
def test_controls_fail_closed_even_without_registry(text, monkeypatch):
    original = builtins.__import__
    def no_registry(name, *args, **kwargs):
        if name.startswith('hermes_cli'):
            raise AssertionError('protected command must not need core import')
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', no_registry)
    policy = classify_native_command(text)
    assert not policy.allowed and not policy.allow_gateway_control
    assert policy.reason == 'native_command_protected'


@pytest.mark.parametrize('text', ['/', '//help', '/help@bot', '/help/x', '/he\x00lp', '/hé lp', '/help;stop'])
def test_malformed_tokens_not_repaired(text):
    policy = classify_native_command(text)
    assert policy.is_command and not policy.allowed and not policy.allow_gateway_control
    assert policy.reason == 'native_command_invalid'


@pytest.mark.parametrize('text', [
    '/bg run something', '/btw question', '/queue next', '/q next', '/steer go',
    '/goal work', '/heartbeat every 1m work', '/loop 1m work', '/review everything',
    '/refine', '/rollback', '/reload-mcp', '/sethome', '/tools', '/not-a-real-command',
])
def test_no_unknown_skill_plugin_or_background_fallback(registry, text):
    policy = classify_native_command(text)
    assert not policy.allowed and not policy.allow_gateway_control
    assert policy.reason in {'native_command_unknown', 'native_command_not_admitted'}


def test_unavailable_registry_fails_closed(monkeypatch):
    original = builtins.__import__
    def no_registry(name, *args, **kwargs):
        if name == 'hermes_cli.commands':
            raise ImportError('absent or incompatible core')
        return original(name, *args, **kwargs)
    monkeypatch.setattr(builtins, '__import__', no_registry)
    policy = classify_native_command('/help')
    assert not policy.allowed and policy.reason == 'native_command_registry_unavailable'
    assert classify_native_command('ordinary text').allowed


def test_live_aliases_metadata_and_gateway_availability(registry, monkeypatch):
    # Only registry metadata is changed: no gateway handler/executor is replaced.
    help_def = registry.resolve_command('help')
    monkeypatch.setitem(registry._COMMAND_LOOKUP, 'new-help-alias', help_def)
    assert classify_native_command('/new-help-alias').canonical_name == 'help'
    monkeypatch.setitem(registry._COMMAND_LOOKUP, 'help', None)
    assert classify_native_command('/help').reason == 'native_command_unknown'
    monkeypatch.setitem(registry._COMMAND_LOOKUP, 'help', dataclasses.replace(help_def, cli_only=True))
    assert classify_native_command('/help').reason == 'native_command_unavailable'
    monkeypatch.setitem(registry._COMMAND_LOOKUP, 'help', dataclasses.replace(help_def, busy_policy='future-unsafe'))
    assert classify_native_command('/help').reason == 'native_command_registry_unavailable'
    monkeypatch.setitem(registry._COMMAND_LOOKUP, 'new-stop-alias', registry.resolve_command('stop'))
    assert classify_native_command('/new-stop-alias').reason == 'native_command_protected'


def test_policy_matches_native_message_parser(registry):
    from gateway.platforms.base import MessageEvent
    for text in ('/reset --yes', '/compact here 2', ' /HELP', '/model custom/model'):
        policy = classify_native_command(text)
        event = MessageEvent(text=text, source=None, allow_gateway_control=policy.allow_gateway_control)
        assert registry.resolve_command(event.get_command()).name == policy.canonical_name
    event = MessageEvent(text='@file:note /approve always', source=None,
                         allow_gateway_control=classify_native_command('@file:note /approve always').allow_gateway_control)
    assert event.get_command() is None


def test_real_runner_dispatch_and_actor_slash_grants(tmp_path):
    if os.environ.get('TALK_NATIVE_GATEWAY_ACCEPTANCE') != '1':
        pytest.skip('opt in with TALK_NATIVE_GATEWAY_ACCEPTANCE=1 (installed Hermes required)')
    root = Path(__file__).resolve().parents[1]
    env = {
        'PATH': str(Path(sys.executable).parent) + ':/usr/bin:/bin', 'LANG': 'C.UTF-8',
        'PYTHONPATH': os.environ.get('PYTHONPATH', str(root)),
        'HOME': str(tmp_path / 'home'), 'HERMES_HOME': str(tmp_path / 'home' / 'test-profile'),
        'TMPDIR': str(tmp_path / 'tmp'), 'HERMES_INSTALL_STATE_DIR': str(tmp_path / 'pm'),
        'HERMES_RUNTIME_DIR': str(tmp_path / 'runtime'), 'HERMES_DISABLE_LAZY_INSTALLS': '1',
        'NEXTCLOUD_TALK_ALLOWED_USERS': 'actor', 'HERMES_PROFILE': 'default',
    }
    for key in ('HOME', 'HERMES_HOME', 'TMPDIR', 'HERMES_INSTALL_STATE_DIR', 'HERMES_RUNTIME_DIR'):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--worker'],
                            cwd=root, env=env, text=True, capture_output=True, timeout=90, check=False)
    (tmp_path / 'commands.stdout').write_text(result.stdout)
    (tmp_path / 'commands.stderr').write_text(result.stderr)
    assert result.returncode == 0, result.stdout + '\n' + result.stderr
    assert 'NATIVE_COMMAND_RUNNER_CONFIRMED' in result.stdout


def _worker():
    import asyncio
    import json
    from types import SimpleNamespace
    home = Path(os.environ['HERMES_HOME'])
    (home / 'config.yaml').write_text(json.dumps({
        'gateway': {'standalone': True, 'multiplex_profiles': False},
        'memory': {'memory_enabled': False, 'user_profile_enabled': False},
    }))
    (home / '.env').write_text('NEXTCLOUD_TALK_ALLOWED_USERS=actor\n')
    # isort: off
    from hermes_plugins.nextcloud_talk.adapter import register
    from gateway.config import GatewayConfig, PlatformConfig, Platform
    from gateway.platform_registry import PlatformEntry, platform_registry
    from gateway.run import GatewayRunner
    from hermes_cli.plugins import discover_plugins
    # isort: on
    discover_plugins()
    fields = {field.name for field in dataclasses.fields(PlatformEntry)}
    def register_platform(**values):
        platform_registry.register(PlatformEntry(**{k: v for k, v in values.items() if k in fields}),
                                   scope=platform_registry.current_scope_key())
    register(SimpleNamespace(register_platform=register_platform))
    native = {
        'TALK_BOT_SECRET': 'command-fixture-only', 'NEXTCLOUD_URL': 'https://cloud.invalid',
        'NEXTCLOUD_USER': 'owner', 'NEXTCLOUD_PASSWORD': 'fixture-only',
        'TALK_BRIDGE_STATE_DIR': str(home / 'talk-state'), 'HERMES_PROFILE': 'default',
        'TALK_ALLOWED_ROOMS': 'room', 'TALK_AUTHORIZED_USERS': 'actor',
        'TALK_WORKERS': '1', 'TALK_NATIVE_LISTEN_PORT': '0', 'HERMES_TOOLSETS': '',
    }
    pconfig = PlatformConfig(enabled=True, extra={
        'mode': 'native', 'native': native,
        'group_allow_admin_from': ['different-admin'],
        'group_user_allowed_commands': ['status', 'profile', 'usage'],
    })
    platform = Platform('nextcloud_talk')
    runner = GatewayRunner(GatewayConfig(platforms={platform: pconfig}, multiplex_profiles=False))
    adapter = runner._create_adapter(platform, pconfig)
    assert adapter is not None
    runner.adapters[platform] = adapter
    runner._wire_adapter_handlers(adapter)

    async def scenario():
        for mid, text in enumerate(('/help', '/profile', '/status', '/usage', '/model', '/reset --yes'), 1):
            policy = classify_native_command(text)
            assert policy.allowed
            event = adapter.build_native_event({'token': 'room', 'actor_user_id': 'actor',
                                                'message_id': mid, 'message': text})
            # This is the exact narrow integration contract, not a fake dispatcher.
            event.allow_gateway_control = policy.allow_gateway_control
            source = event.source
            assert source.profile is None and source.user_id == 'actor'
            assert source._transport_adapter_ref() is adapter
            assert event.metadata == {} and not event.internal and not source.role_authorized
            assert adapter.toolsets_for_source(source) == []
            assert runner._is_user_authorized_for_source(source)
            denial = runner._check_slash_access(source, policy.canonical_name)
            result = await runner._handle_message(event)
            assert result, (text, result)
            if policy.canonical_name in {'model', 'new'}:
                assert denial and result == denial, (text, result, denial)
            else:
                assert denial is None
            assert event.source is source and source.profile is None
        assert not runner._snapshot_running_agents(), 'commands unexpectedly launched an agent'
    asyncio.run(scenario())
    print('NATIVE_COMMAND_RUNNER_CONFIRMED')


if __name__ == '__main__' and '--worker' in sys.argv:
    _worker()
