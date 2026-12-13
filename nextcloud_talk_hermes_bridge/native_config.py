"""Instance-local native configuration; never writes environment or bridge globals.

PlatformConfig.extra['native'] is a string-valued operator map, not incoming JSON.
Required: TALK_BOT_SECRET, NEXTCLOUD_URL, NEXTCLOUD_USER, NEXTCLOUD_PASSWORD,
TALK_BRIDGE_STATE_DIR (absolute), HERMES_PROFILE, TALK_ALLOWED_ROOMS (CSV).
Policy: existing TALK_AUTHORIZED_USERS/TALK_ADMIN_USERS/TALK_DENIED_USERS,
TALK_DENIED_ROOMS, TALK_POLICY_ROUTES/TALK_POLICY_USERS (JSON strings),
HERMES_TOOLSETS (CSV; default web), TALK_ALLOW_SHARED_NATIVE_PROFILE and
TALK_USER_ISOLATION. Gateway's separate NEXTCLOUD_TALK_ALLOWED_USERS remains
required by its own authorization policy; this adapter does not replace it.
Bounds/storage: existing BridgeSettings keys, including TALK_QUEUE_DB and
TALK_INSTANCE_ID, are passed unchanged to the one BridgeRuntime.
Native options: TALK_NATIVE_LISTEN_HOST (127.0.0.1), TALK_NATIVE_LISTEN_PORT
(8783; 0 selects a test ephemeral port), TALK_NATIVE_COMPLETION_TIMEOUT (86400),
TALK_NATIVE_DRAIN_TIMEOUT (30), TALK_NATIVE_ALLOW_LOOPBACK_HTTP (0; test-only 1).
Native ingress is POST /hook. TLS termination/trusted proxy is operator-owned.
Never configure a legacy CLI bridge to own the same bot callback/queue.
"""
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from .config import BridgeSettings, integer
from .permissions import PermissionPolicy


@dataclass(frozen=True)
class NativeConfig:
    env: Mapping[str, str] = field(repr=False)
    bot_secret: str = field(repr=False)
    base_url: str
    owner_username: str = field(repr=False)
    owner_password: str = field(repr=False)
    listen_host: str = '127.0.0.1'
    listen_port: int = 8783
    completion_timeout: int = 86400
    drain_timeout: int = 30
    allow_loopback_http: bool = False

    @classmethod
    def from_extra(cls, extra):
        # This map is supplied by the operator/plugin factory, not HTTP metadata.
        values = extra.get('native')
        if not isinstance(values, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                               for k, v in values.items()):
            raise ValueError('native_config_required')
        env = dict(values)
        for name in ('TALK_BOT_SECRET', 'NEXTCLOUD_URL', 'NEXTCLOUD_USER', 'NEXTCLOUD_PASSWORD',
                     'TALK_BRIDGE_STATE_DIR', 'HERMES_PROFILE', 'TALK_ALLOWED_ROOMS'):
            if not env.get(name):
                raise ValueError('native_config_required_' + name)
        for name in ('TALK_BRIDGE_STATE_DIR', 'TALK_QUEUE_DB'):
            if name in env and not Path(env[name]).is_absolute():
                raise ValueError('native_path_must_be_absolute_' + name)
        env.setdefault('HERMES_TOOLSETS', 'web')
        if env.get('TALK_POLICY_MODE', 'secure') != 'secure':
            raise ValueError('native_secure_policy_required')
        BridgeSettings.from_env(env)
        policy = PermissionPolicy.from_env(env)
        if not policy.rooms or not (policy.users | policy.admins):
            raise ValueError('native_explicit_rooms_and_actors_required')
        if any(route.get('profile', policy.profile) != policy.profile
               for route in (*policy.routes.values(), *policy.user_routes.values())):
            raise ValueError('native_one_instance_per_profile_required')
        local = env.get('TALK_NATIVE_ALLOW_LOOPBACK_HTTP', '0')
        if local not in ('0', '1'):
            raise ValueError('native_invalid_loopback_flag')
        if env.get('TALK_NATIVE_REACTIONS', '0') not in ('0', '1'):
            raise ValueError('native_invalid_reaction_flag')
        host = env.get('TALK_NATIVE_LISTEN_HOST', '127.0.0.1')
        if not host or any(ord(c) < 33 for c in host):
            raise ValueError('native_invalid_listen_host')
        return cls(MappingProxyType(env), env['TALK_BOT_SECRET'], env['NEXTCLOUD_URL'],
                   env['NEXTCLOUD_USER'], env['NEXTCLOUD_PASSWORD'], host,
                   integer(env, 'TALK_NATIVE_LISTEN_PORT', 8783, 0, 65535),
                   integer(env, 'TALK_NATIVE_COMPLETION_TIMEOUT', 86400, 1, 2678400),
                   integer(env, 'TALK_NATIVE_DRAIN_TIMEOUT', 30, 1, 300), local == '1')
