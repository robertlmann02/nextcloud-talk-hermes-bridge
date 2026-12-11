"""Opt-in stdlib SDK subprocess transport, independent Hermes Python executable.

callback(request) returns 'once'/'deny' for approval, text for clarification, or
None after request.respond(). Callback must observe request.cancel_event; it
runs off the pipe-draining loop. Authentication belongs to the caller, which
constructs Binding from trusted event metadata, never from model/prompt text.
No automatic CLI fallback: CLI does not provide these SDK callbacks.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import queue
import selectors
import signal
import subprocess
import threading
import time
from typing import Any, Callable, Mapping

MAX_FRAME = 1024 * 1024


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('duplicate_key')
        obj[key] = value
    return obj


@dataclass(frozen=True)
class Binding:
    run_id: str
    actor_id: str
    room_id: str

    def __post_init__(self):
        if any(not isinstance(v, str) or not v or len(v) > 512 for v in self.as_dict().values()):
            raise ValueError('Trusted stable caller/run identifiers required')

    def as_dict(self):
        return dict(run_id=self.run_id, actor_id=self.actor_id, room_id=self.room_id)


@dataclass
class CallbackRequest:
    kind: str
    id: str
    display: str
    binding: Binding
    cancel_event: threading.Event
    _send: Callable[[dict], None] = field(repr=False)
    _used: bool = field(default=False, init=False)
    _lock: Any = field(default_factory=threading.Lock, repr=False)

    def respond(self, value):
        with self._lock:
            if self._used or self.cancel_event.is_set():
                return False
            if self.kind == 'approval' and value not in ('once', 'deny'):
                raise ValueError('Only single-action approval supported')
            if not isinstance(value, str) or len(value.encode()) > MAX_FRAME // 2:
                raise ValueError('Invalid response')
            self._used = True
            try:
                self._send({'type': 'response', 'id': self.id, 'value': value, **self.binding.as_dict()})
            except Exception:
                self._used = False
                raise
            return True


@dataclass(frozen=True)
class SDKResult:
    returncode: int
    stdout: str = ''
    stderr: str = ''
    timed_out: bool = False
    cancelled: bool = False
    truncated: bool = False
    pid: int | None = None
    diagnostic: str = ''
    elapsed: float = 0
    cancel_requested: bool = False
    needs_review: bool = False
    cancellation_confirmed: bool = False
    background_notice_sent: bool = False
    metadata: dict = field(default_factory=dict)


class SDKClient:
    def __init__(self, python_executable, *, runtime_root, profile_home, state_home,
                 toolsets=None, skills=(), max_turns=None, system_prompt='', cwd=None,
                 hard_timeout=3600, callback_timeout=300, env: Mapping | None = None,
                 entry_path=None):
        for value in (hard_timeout, callback_timeout):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= 86400:
                raise ValueError('Invalid deadline')
        if toolsets is not None and (not isinstance(toolsets, (list, tuple)) or any(not isinstance(x, str) for x in toolsets)):
            raise ValueError('toolsets must be a list, including [] for no tools')
        if not isinstance(skills, (list, tuple)) or any(not isinstance(x, str) for x in skills):
            raise ValueError('skills must be a list of names')
        if max_turns is not None and (type(max_turns) is not int or not 0 < max_turns <= 10000):
            raise ValueError('Finite turn limit required')
        if not isinstance(system_prompt, str):
            raise ValueError('system_prompt must be text')
        self.python = str(python_executable)
        self.entry = str(entry_path or Path(__file__).with_name('sdk_entry.py'))
        self.options: dict[str, Any] = dict(runtime_root=str(runtime_root), profile_home=str(profile_home),
            state_home=str(state_home), toolsets=list(toolsets) if toolsets is not None else None,
            skills=list(skills), max_turns=max_turns, system_prompt=system_prompt,
            cwd=str(cwd) if cwd else None, budget=hard_timeout, callback_timeout=callback_timeout)
        self.timeout = float(hard_timeout)
        self.env = dict(os.environ if env is None else env)
        if any(not isinstance(k, str) or not isinstance(v, str) or '\x00' in k or '\x00' in v or '=' in k for k, v in self.env.items()):
            raise ValueError('Invalid subprocess environment')

    def run(self, prompt, *, binding: Binding, callback=None, cancel_event=None,
            approval_callback=None, clarify_callback=None, progress_callback=None):
        if not isinstance(binding, Binding) or not isinstance(prompt, str) or not prompt:
            raise ValueError('Prompt and trusted Binding required')
        first = self._encode({'type': 'start', 'binding': binding.as_dict(), 'options': self.options, 'prompt': prompt})
        start = time.monotonic()
        cancel = cancel_event or threading.Event()
        stop = threading.Event()
        incoming, outgoing = queue.Queue(1), queue.Queue(1)
        failure = ''
        result = None
        timed_out = requested = False
        seen = set()
        pending = first
        frame_buffer = bytearray()
        active = None
        callback_started = start

        def send(frame):
            outgoing.put_nowait(self._encode(frame))

        def dispatch():
            last_progress = start
            while not stop.is_set():
                try:
                    request = incoming.get(timeout=.05)
                except queue.Empty:
                    if progress_callback and time.monotonic() - last_progress >= 30:
                        last_progress = time.monotonic()
                        try:
                            progress_callback('heartbeat', last_progress - start)
                        except Exception:
                            pass
                    continue
                handler = callback or (approval_callback if request.kind == 'approval' else clarify_callback)
                try:
                    answer = handler(request) if handler else ('deny' if request.kind == 'approval' else '')
                    if answer is not None:
                        request.respond(answer)
                except Exception:
                    try:
                        request.respond('deny' if request.kind == 'approval' else '')
                    except Exception:
                        pass
        worker = threading.Thread(target=dispatch, daemon=True, name='sdk-callback')
        selector = selectors.DefaultSelector()
        try:
            proc = subprocess.Popen([self.python, self.entry], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=self.env, cwd=self.options['cwd'], start_new_session=True, bufsize=0)
        except OSError:
            selector.close()
            return SDKResult(1, diagnostic='sdk_unavailable', elapsed=time.monotonic() - start,
                             metadata={'transport': 'sdk', 'callbacks': True})
        assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
        worker.start()
        try:
            for stream, name in ((proc.stdout, 'stdout'), (proc.stderr, 'stderr'), (proc.stdin, 'stdin')):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, selectors.EVENT_WRITE if name == 'stdin' else selectors.EVENT_READ, name)
            while True:
                now = time.monotonic()
                if cancel.is_set() or now - start >= self.timeout:
                    timed_out = not cancel.is_set()
                    requested = cancel.is_set()
                    failure = 'timeout' if timed_out else 'cancel_requested'
                    break
                if active is not None and not active._used and now - callback_started >= self.options['callback_timeout']:
                    timed_out = True
                    failure = 'callback_timeout'
                    break
                if not pending:
                    try:
                        pending = outgoing.get_nowait()
                    except queue.Empty:
                        pass
                if pending:
                    try:
                        selector.get_key(proc.stdin)
                    except KeyError:
                        selector.register(proc.stdin, selectors.EVENT_WRITE, 'stdin')
                for key, _ in selector.select(.05):
                    if key.data == 'stdin':
                        if pending:
                            count = os.write(key.fd, pending)
                            pending = pending[count:]
                        if not pending:
                            selector.unregister(proc.stdin)
                        continue
                    data = os.read(key.fd, 65536)
                    if not data:
                        selector.unregister(key.fileobj)
                        continue
                    if key.data == 'stderr':
                        continue  # continuously drain, never retain private diagnostics
                    frame_buffer.extend(data)
                    while b'\n' in frame_buffer:
                        raw, _, rest = frame_buffer.partition(b'\n')
                        frame_buffer[:] = rest
                        if len(raw) + 1 > MAX_FRAME:
                            raise ValueError('oversized_frame')
                        frame = json.loads(raw, object_pairs_hook=_unique_object,
                            parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid_number')))
                        if not isinstance(frame, dict) or any(frame.get(k) != v for k, v in binding.as_dict().items()):
                            raise ValueError('foreign_frame')
                        kind = frame.get('type')
                        if kind == 'result':
                            if (active is not None and not active._used) or result is not None or type(frame.get('exit_code')) is not int or frame.get('exit_code') not in (0, 1) or not isinstance(frame.get('text'), str):
                                raise ValueError('invalid_result')
                            result = frame
                        elif kind in ('approval', 'clarify'):
                            ident = frame.get('id')
                            if (active is not None and not active._used) or result is not None or not isinstance(ident, str) or not 16 <= len(ident) <= 128 or ident in seen or len(seen) >= 1024 or not isinstance(frame.get('display'), str):
                                raise ValueError('invalid_callback')
                            if set(frame) != {'type', 'id', 'display', *binding.as_dict()}:
                                raise ValueError('invalid_callback_fields')
                            seen.add(ident)
                            active = CallbackRequest(kind, ident, frame['display'], binding, stop, send)
                            callback_started = now
                            incoming.put_nowait(active)
                        else:
                            raise ValueError('unexpected_frame')
                    if len(frame_buffer) >= MAX_FRAME:
                        raise ValueError('oversized_frame')
                if proc.poll() is not None and not any(k.data in ('stdout', 'stderr') for k in selector.get_map().values()):
                    break
            if frame_buffer and not failure:
                failure = 'incomplete_frame'
        except (OSError, ValueError, RecursionError, queue.Full):
            failure = 'sdk_protocol_error'
        finally:
            stop.set()
            # Include descendants even if leader exited; never leave holding pipes.
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=.3)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=5)
            selector.close()
            for stream in (proc.stdin, proc.stdout, proc.stderr):
                stream.close()
            worker.join(timeout=.2)
        ok = result is not None and not failure and proc.returncode == result['exit_code']
        return SDKResult(returncode=result['exit_code'] if ok else 1,
            stdout=result['text'] if ok else '', timed_out=timed_out,
            pid=proc.pid, diagnostic=failure or ('' if ok else 'sdk_unavailable'),
            elapsed=time.monotonic() - start, cancel_requested=requested,
            needs_review=bool(failure), metadata={'transport': 'sdk', 'callbacks': True})

    @staticmethod
    def _encode(frame):
        data = json.dumps(frame, ensure_ascii=False, allow_nan=False).encode() + b'\n'
        if len(data) > MAX_FRAME:
            raise ValueError('Frame limit exceeded')
        return data
