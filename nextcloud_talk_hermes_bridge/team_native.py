"""Bounded, draft-only native specialist subprocesses (never CLI/gateway).

The trusted engine owns scope/model selection; prompt text cannot change policy.
Processes share no home/session; only their strictly scoped Mann DB persists.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import threading
import time
import uuid

from .team_memory import namespace_for, private_directory

MAX_FRAME = 1024 * 1024
ALLOWED_TOOLS = frozenset({'web_search', 'web_extract'})


@dataclass(frozen=True)
class WorkerRequest:
    scope_key: str
    specialist_id: str
    instructions: str
    prompt: str
    model: str = ''
    toolsets: tuple[str, ...] = ()
    max_turns: int = 3
    timeout_seconds: int = 120
    max_output_chars: int = 12000
    max_tokens: int = 4000

    def validate(self):
        namespace_for(self.scope_key, self.specialist_id)
        if self.specialist_id.startswith('__'):
            raise ValueError('Reserved specialist identity')
        for name, limit in (('instructions', 32000), ('prompt', 128000), ('model', 256)):
            value = getattr(self, name)
            if not isinstance(value, str) or len(value) > limit:
                raise ValueError('Invalid specialist ' + name)
        if not self.prompt.strip():
            raise ValueError('Empty specialist prompt')
        if not isinstance(self.toolsets, (tuple, list)) or any(x != 'web' for x in self.toolsets) or len(self.toolsets) > 1:
            raise ValueError('Specialists allow only no tools or web')
        for name, limit in (('max_turns', 12), ('timeout_seconds', 600), ('max_output_chars', 64000), ('max_tokens', 16000)):
            if type(getattr(self, name)) is not int or not 0 < getattr(self, name) <= limit:
                raise ValueError('Invalid specialist ' + name)


def worker_token_reservation(prompt, instructions, max_turns, max_tokens, web=False):
    """Conservative admission units, NOT exact BPE tokens or a dollar cap.

    Reserve native prompt/schema/protocol overhead and bounded recalled memory
    on every turn. The worker checks the COMPLETE serialized request against
    this aggregate before each wire send; growth beyond it is refused.
    """
    base = len(json.dumps([prompt, instructions], ensure_ascii=True).encode())
    return max_turns * (base + 98304 + (128000 if web else 0) + max_tokens) + max_turns * (max_turns - 1) // 2 * max_tokens * 8


def worker_environment(home: Path, python_executable: str) -> dict[str, str]:
    # An allowlist, not an ever-growing list of session markers to remove.
    allowed = {'LANG', 'LC_ALL', 'TZ', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'REQUESTS_CA_BUNDLE',
               'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy'}
    env = {k: v for k, v in os.environ.items() if k in allowed}
    env.update({'PATH': str(Path(python_executable).parent) + ':/usr/bin:/bin',
        'HOME': str(home), 'HERMES_HOME': str(home), 'TMPDIR': str(home / 'tmp'),
        'XDG_CONFIG_HOME': str(home / 'xdg-config'), 'XDG_CACHE_HOME': str(home / 'xdg-cache'),
        'XDG_DATA_HOME': str(home / 'xdg-data'), 'HERMES_DISABLE_LAZY_INSTALLS': '1',
        'HERMES_INSTALL_STATE_DIR': str(home / 'install-state'),
        'HERMES_RUNTIME_DIR': str(home / 'runtime'), 'HERMES_SAFE_MODE': '1',
        'PYTHONNOUSERSITE': '1', 'PYTHONUNBUFFERED': '1'})
    return env


def uncertain(error):
    error.needs_review = True
    return error


class NativeSpecialistRunner:
    def __init__(self, runtime_root: Path, python_executable: str, profile_home: Path, state_dir: Path):
        self.runtime_root = Path(runtime_root).resolve(strict=True)
        self.python_executable = str(Path(python_executable).absolute())
        self.profile_home = Path(profile_home).resolve(strict=True)
        candidate = Path(state_dir).absolute()
        if candidate == self.profile_home or candidate in self.profile_home.parents:
            raise ValueError('Team state cannot replace trusted profile')
        self.state_dir = private_directory(candidate)
        # Optional defense in depth. The engine must configure its allowlist;
        # None means requests are already operator-selected by that engine.
        self.allowed_models: frozenset[str] | None = None

    def _command(self):
        return [self.python_executable, '-I', str(Path(__file__).with_name('team_worker.py'))]

    @staticmethod
    def _kill(proc):
        # SIGKILL the whole group even if its leader already exited. No detached
        # browser/shell side effects are admissible in this draft-only surface.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)

    def run(self, request: WorkerRequest, cancel_event: threading.Event) -> dict:
        request.validate()
        if self.allowed_models is not None and request.model not in self.allowed_models:
            raise ValueError('Specialist model not allowlisted')
        if cancel_event.is_set():
            raise InterruptedError('Specialist cancelled before start')
        scope = private_directory(self.state_dir / 'workers' / namespace_for(request.scope_key, request.specialist_id))
        home = private_directory(scope / uuid.uuid4().hex)
        private_directory(home / 'tmp')
        payload = json.dumps({'request': asdict(request), 'runtime_root': str(self.runtime_root),
            'profile_home': str(self.profile_home), 'state_dir': str(self.state_dir), 'home': str(home)},
            ensure_ascii=True, allow_nan=False).encode() + b'\n'
        if len(payload) > MAX_FRAME:
            raise ValueError('Specialist input frame too large')
        deadline = time.monotonic() + request.timeout_seconds
        proc = subprocess.Popen(self._command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, cwd=home, env=worker_environment(home, self.python_executable),
            start_new_session=True, bufsize=0, umask=0o077)
        assert proc.stdin is not None and proc.stdout is not None
        data = bytearray()
        sent = 0
        try:
            with selectors.DefaultSelector() as selector:
                os.set_blocking(proc.stdin.fileno(), False)
                os.set_blocking(proc.stdout.fileno(), False)
                selector.register(proc.stdin, selectors.EVENT_WRITE)
                selector.register(proc.stdout, selectors.EVENT_READ)
                while selector.get_map() or proc.poll() is None:
                    if cancel_event.is_set():
                        raise uncertain(InterruptedError('Specialist cancelled; needs_review'))
                    if time.monotonic() >= deadline:
                        raise uncertain(TimeoutError('Specialist deadline; needs_review'))
                    for key, _ in selector.select(min(.05, max(0, deadline - time.monotonic()))):
                        if key.fileobj is proc.stdin:
                            try:
                                sent += os.write(proc.stdin.fileno(), payload[sent:sent + 65536])
                            except BrokenPipeError:
                                sent = len(payload)
                            if sent == len(payload):
                                selector.unregister(proc.stdin)
                                proc.stdin.close()
                        else:
                            chunk = os.read(proc.stdout.fileno(), 65536)
                            if not chunk:
                                selector.unregister(proc.stdout)
                            else:
                                data.extend(chunk)
                                if len(data) > MAX_FRAME:
                                    raise uncertain(RuntimeError('Specialist output frame exceeded; needs_review'))
                code = proc.wait(timeout=max(.01, deadline - time.monotonic()))
            if code != 0:
                raise uncertain(RuntimeError('Native specialist failed; needs_review'))
            try:
                result = json.loads(data)
            except (ValueError, UnicodeError, RecursionError):
                raise uncertain(RuntimeError('Invalid specialist protocol; needs_review')) from None
            if not isinstance(result, dict) or set(result) != {'text', 'input_tokens', 'output_tokens', 'session_id'}:
                raise uncertain(RuntimeError('Invalid specialist receipt; needs_review'))
            if (not isinstance(result['text'], str) or not result['text'].strip()
                    or len(result['text']) > request.max_output_chars
                    or not isinstance(result['session_id'], str) or not 1 <= len(result['session_id']) <= 256
                    or any(type(result[k]) is not int or result[k] < 0 for k in ('input_tokens', 'output_tokens'))
                    or result['input_tokens'] + result['output_tokens'] <= 0):
                raise uncertain(RuntimeError('Invalid/unmetered specialist outcome; needs_review'))
            return result
        finally:
            self._kill(proc)
            if not proc.stdin.closed:
                proc.stdin.close()
            proc.stdout.close()
