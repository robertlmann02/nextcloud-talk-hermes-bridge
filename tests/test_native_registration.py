"""Selection/registration contracts, not native runtime acceptance."""
import importlib
import json
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from hermes_plugins.nextcloud_talk import adapter as registration


class FixtureNativeAdapter:
    def __init__(self, config):
        self.config = config


def fixture_module(valid=True):
    return SimpleNamespace(NextcloudTalkAdapter=FixtureNativeAdapter,
                           validate_native_config=lambda config: valid and config.extra['native'] == {'fixture': True})


@pytest.fixture(autouse=True)
def operator_env(monkeypatch):
    for key in ('NEXTCLOUD_TALK_MODE', 'NEXTCLOUD_TALK_NATIVE_CONFIG',
                'NEXTCLOUD_TALK_DELIVER_URL', 'NEXTCLOUD_TALK_DELIVER_SECRET',
                'NEXTCLOUD_TALK_HOME_ROOM'):
        monkeypatch.delenv(key, raising=False)


def test_default_factory_preserves_legacy_cron():
    config = SimpleNamespace(extra={})
    assert isinstance(registration.adapter_factory(config), registration.NextcloudTalkCronAdapter)


def test_explicit_legacy_overrides_native_environment(monkeypatch):
    monkeypatch.setenv('NEXTCLOUD_TALK_MODE', 'native')
    config = SimpleNamespace(extra={'mode':'legacy'})
    assert isinstance(registration.adapter_factory(config), registration.NextcloudTalkCronAdapter)


@pytest.mark.parametrize('mode', ['unknown', 'Native', '', True, [], None])
def test_invalid_selection_never_falls_back(mode):
    config = SimpleNamespace(extra={'mode':mode})
    with pytest.raises(ValueError, match='invalid_nextcloud_mode'):
        registration.adapter_factory(config)
    assert registration.validate_config(config) is False


def test_native_factory_copies_exact_operator_config():
    config = SimpleNamespace(extra={'mode':'native', 'native':{'fixture':True}})
    with patch.dict(sys.modules, {'hermes_plugins.nextcloud_talk.native_adapter': fixture_module()}):
        result = registration.adapter_factory(config)
        assert isinstance(result, FixtureNativeAdapter)
        assert result.config is not config
        assert result.config.extra == config.extra
        assert result.config.extra is not config.extra
        assert registration.validate_config(config)


def test_env_native_json_hydration_no_legacy_secrets(monkeypatch):
    monkeypatch.setenv('NEXTCLOUD_TALK_MODE', 'native')
    monkeypatch.setenv('NEXTCLOUD_TALK_NATIVE_CONFIG', json.dumps({'fixture':True}))
    with patch.dict(sys.modules, {'hermes_plugins.nextcloud_talk.native_adapter': fixture_module()}):
        result = registration._env_enablement()
        assert result == {'extra':{'mode':'native','native':{'fixture':True}}}
        assert registration.is_connected()


@pytest.mark.parametrize('payload', ['[]', 'null', 'not json', ''])
def test_bad_native_json_fails_closed(monkeypatch, payload):
    monkeypatch.setenv('NEXTCLOUD_TALK_MODE', 'native')
    monkeypatch.setenv('NEXTCLOUD_TALK_NATIVE_CONFIG', payload)
    with patch.dict(sys.modules, {'hermes_plugins.nextcloud_talk.native_adapter': fixture_module()}):
        assert registration.validate_config() is False
        with pytest.raises((ValueError, TypeError)):
            registration.adapter_factory(SimpleNamespace(extra={}))


def test_native_failure_never_selects_legacy():
    class FailingNative:
        def __init__(self, config):
            raise RuntimeError('fixture_native_unavailable')
    module = SimpleNamespace(NextcloudTalkAdapter=FailingNative)
    with patch.dict(sys.modules, {'hermes_plugins.nextcloud_talk.native_adapter':module}):
        with pytest.raises(RuntimeError, match='fixture_native_unavailable'):
            registration.adapter_factory(SimpleNamespace(extra={'mode':'native','native':{}}))


def test_registry_never_trusts_entire_chat_platform():
    context = SimpleNamespace(register_platform=lambda **fields: fields)
    captured = {}
    context.register_platform = lambda **fields: captured.update(fields)
    registration.register(context)
    assert captured['adapter_factory'] is registration.adapter_factory
    assert captured['trusted_inbound'] is False
    assert captured['allowed_users_env'] == 'NEXTCLOUD_TALK_ALLOWED_USERS'
    assert captured['standalone_sender_fn'] is registration._standalone_send


@pytest.mark.parametrize('mode,error', [('native',RuntimeError),('typo',ValueError)])
def test_standalone_native_guard_runs_before_queue_or_listener(monkeypatch, mode, error):
    bridge = importlib.import_module('nextcloud_talk_hermes_bridge.bridge')
    monkeypatch.setenv('NEXTCLOUD_TALK_MODE', mode)
    with patch.object(bridge, 'BridgeRuntime') as queue, patch.object(bridge,'BoundedHTTPServer') as listener:
        with pytest.raises(error):
            bridge.main()
        queue.assert_not_called()
        listener.assert_not_called()
