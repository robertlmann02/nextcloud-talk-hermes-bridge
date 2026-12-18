"""Scoped Mann Memory binding. These APIs are trusted-engine APIs, never tools.

This is a namespace capability boundary, not an OS sandbox against same-UID code.
No model can approve shared facts or select a memory namespace.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
from pathlib import Path


def namespace_for(scope_key: str, specialist_id: str) -> str:
    if not isinstance(scope_key, str) or not scope_key or len(scope_key) > 512:
        raise ValueError('Invalid owner scope')
    if not isinstance(specialist_id, str) or not specialist_id or len(specialist_id) > 128:
        raise ValueError('Invalid specialist')
    # Length-prefixed JSON avoids delimiter collisions; no raw owner IDs on disk.
    return 'team_' + hashlib.sha256(json.dumps([scope_key, specialist_id], ensure_ascii=True).encode()).hexdigest()[:56]


def private_directory(path: Path) -> Path:
    path = Path(path).absolute()
    if path.is_symlink():
        raise RuntimeError('Symlink state directory refused')
    if not path.parent.exists():
        private_directory(path.parent)
    path.mkdir(mode=0o700, exist_ok=True)
    if path.resolve() != path or path.stat().st_uid != os.getuid():
        raise RuntimeError('State directory must be owned and symlink-free')
    path.chmod(0o700)
    return path


def load_mann_provider_class(profile_home: Path):
    """Discover the installed provider using Hermes's actual precedence rules.

    No provider is initialized while the trusted profile is selected. No private
    identity, memory database, or standing instructions are read from that home.
    """
    from hermes_constants import set_hermes_home_override, reset_hermes_home_override
    from plugins.memory import load_memory_provider
    token = set_hermes_home_override(profile_home)
    try:
        discovered = load_memory_provider('mann_memory', register_skills=False)
    finally:
        reset_hermes_home_override(token)
    if discovered is None:
        raise RuntimeError('Scoped Mann Memory is unavailable')
    cls = type(discovered)
    # Fail closed on old/unhardened provider versions. The permission/guard
    # modules must belong to this loader-selected package, not a sibling copy.
    import importlib
    package = cls.__module__.rpartition('.')[0]
    permissions = importlib.import_module(package + '.permissions')
    security = importlib.import_module(package + '.security')
    if not callable(getattr(cls, '_make_policy', None)) or not callable(getattr(security, 'memory_guard', None)):
        raise RuntimeError('Mann Memory lacks lifecycle guard')
    if not hasattr(permissions, 'AuthorizedStore'):
        raise RuntimeError('Mann Memory lacks ID ownership guard')
    return cls


def provider_config(state_dir: Path, scope_key: str, specialist_id: str) -> dict:
    root = private_directory(Path(state_dir) / 'mann-memory')
    database = root / 'team.sqlite3'
    if database.is_symlink():
        raise RuntimeError('Symlink database refused')
    # Precreate with private mode; SQLite sidecars inherit private umask in worker.
    fd = os.open(database, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    database.chmod(0o600)
    namespace = namespace_for(scope_key, specialist_id)
    return {'namespace': namespace, 'allowed_namespaces': [namespace],
            'access_mode': 'namespace', 'read_only_namespaces': [],
            'namespace_aliases': {}, 'db_path': str(database),
            'portability_root': str(root / 'transfers'),
            'sync_turns': True, 'auto_propose': True, 'auto_dream': False,
            'assistant_handle': namespace, 'context_limit': 4}


def bounded_memory_context(provider, text, limit):
    """Truncate DATA before JSON framing, never cut off the safety envelope."""
    low, high = 0, min(len(text), limit)
    if len(provider._untrusted('')) > limit:
        raise RuntimeError('Memory framing exceeds recall budget')
    while low < high:
        middle = (low + high + 1) // 2
        if len(provider._untrusted(text[:middle])) <= limit:
            low = middle
        else:
            high = middle - 1
    return provider._untrusted(text[:low])


def make_lifecycle_provider(provider_class, state_dir: Path, scope_key: str, specialist_id: str):
    """Ordinary (not side-agent) lifecycle with ZERO model-callable memory APIs."""
    if specialist_id.startswith('__'):
        raise ValueError('Reserved specialist identity')

    class SpecialistMemory(provider_class):
        def get_tool_schemas(self):
            return []

        def sync_turn(self, user_content, assistant_content, **kwargs):
            # Engine/model text is not authenticated human testimony.
            kwargs['turn_author'] = {'id': namespace_for(scope_key, specialist_id), 'is_bot': True}
            return super().sync_turn(user_content, assistant_content, **kwargs)

        def prefetch(self, query, *, session_id=''):
            context = super().prefetch(query, session_id=session_id)
            # Native Mann prefetch only recalls facts. Include this specialist's
            # own guarded historical turns without granting memory tools.
            reply = json.loads(self.handle_tool_call('mann_memory_search',
                {'query': query, 'include_turns': True, 'limit': 4}))
            turns = reply.get('turns', [])[:4] if reply.get('success') else []
            if turns:
                context += '\n' + self._untrusted(json.dumps({'historical_turns': turns}, ensure_ascii=True))
            # Bound the aggregate, not each turn independently. Preserve the
            # provider's untrusted-data envelope even when truncating history.
            return bounded_memory_context(self, context, 8000)

    return SpecialistMemory(provider_config(state_dir, scope_key, specialist_id))


def initialize_manager(provider, session_id: str, home: Path):
    from agent.memory_manager import MemoryManager
    manager = MemoryManager()
    manager.add_provider(provider)  # Native indexes schemas before initialize.
    manager.initialize_all(session_id=session_id, hermes_home=str(home), agent_context='primary')
    if not getattr(provider, '_initialized', False) or manager.providers != [provider]:
        raise RuntimeError('Scoped memory initialization failed')
    policy = provider._access_policy
    if policy.admin or policy.namespaces != frozenset([provider._namespace]):
        raise RuntimeError('Scoped memory grant mismatch')
    return manager


class ApprovedProjectFacts:
    """Trusted engine only: a separate strict namespace holding approved facts.

    The engine must derive approval from its authenticated owner ledger; a model
    response or user-supplied dictionary is NOT an approval receipt. This class
    is never registered with AIAgent/MemoryManager or exposed as a tool.
    """
    def __init__(self, provider_class, state_dir: Path, scope_key: str, home: Path):
        self._provider = provider_class(provider_config(state_dir, scope_key, '__approved_project_facts__'))
        self._provider.initialize(session_id=namespace_for(scope_key, '__approved_project_facts__'), hermes_home=str(home))

    def add(self, fact: str, *, owner_approved: bool, approved_by: str) -> str:
        if owner_approved is not True or not isinstance(approved_by, str) or not approved_by.strip():
            raise PermissionError('Authenticated owner approval required')
        if not isinstance(fact, str) or not fact.strip() or len(fact) > 8000:
            raise ValueError('Invalid project fact')
        result = json.loads(self._provider.handle_tool_call('mann_memory_store', {'content': fact, 'memory_type': 'fact'}))
        if not result.get('success') or result.get('quarantined'):
            raise RuntimeError('Project fact refused by memory guard')
        return result['memory']['id']

    def context(self, query: str) -> str:
        return bounded_memory_context(self._provider, self._provider.prefetch(query, session_id=''), 2000)

    def close(self):
        self._provider.shutdown()


def provider_source(provider_class) -> str:
    return inspect.getfile(provider_class)
