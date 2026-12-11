"""Bounded POSIX subprocess transport; no imports of Hermes or gateway startup.

Callbacks run outside the pipe consumer. Approval callbacks receive an
ApprovalRequest and return a native stdin choice (o/s/a/d), or None after using
request.respond(). They MUST observe request.cancel_event when waiting. Progress
callbacks receive (kind, elapsed_seconds) and must be bounded/cooperative.
This controls the local process group, not detached gateway-owned work. A
post-launch stop is cancel_requested/needs_review, NOT cancelled: native exit
130 (including stream-json result 130) does not prove engine settlement.
"""
from __future__ import annotations

import codecs
from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import queue
import re
import selectors
import signal
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Mapping, Sequence

DEFAULT_TOOLSETS = "web,vision"


@dataclass(frozen=True)
class HermesResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    cancelled: bool = False
    truncated: bool = False
    pid: int | None = None
    diagnostic: str = ""
    elapsed: float = 0.0
    background_notice_sent: bool = False
    metadata: dict = field(default_factory=dict)
    cancel_requested: bool = False
    needs_review: bool = False
    cancellation_confirmed: bool = False


@dataclass
class ApprovalRequest:
    prompt: str
    allow_permanent: bool
    cancel_event: threading.Event
    _responses: queue.Queue = field(repr=False)
    allow_session: bool = False
    allowed_choices: frozenset[str] = frozenset({"o", "d"})
    _used: bool = field(default=False, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def from_prompt(cls, prompt, cancel_event, responses):
        # Current native English CLI uses Choice [o/s/a/D]; legacy
        # bridge fixtures also use Choice [o] [s] [a] [d]. Parse ONLY the
        # choice line, never bracket text embedded in the proposed command.
        choice_line = prompt.rsplit("Choice [", 1)[-1].split("\n", 1)[0].split(":", 1)[0]
        groups = re.findall(r"\[([osad](?:/[osad])*)\]", "[" + choice_line, re.I)
        choices = frozenset(c.lower() for group in groups for c in group.split("/")) | {"d"}
        return cls(prompt, "a" in choices, cancel_event, responses,
                   allow_session="s" in choices, allowed_choices=choices)

    @property
    def native_choices(self):
        return {name: char for name, char in
                (("once", "o"), ("session", "s"), ("always", "a"), ("deny", "d"))
                if char in self.allowed_choices}

    def respond(self, choice: str) -> bool:
        """Single-use, bounded native choices only; never arbitrary stdin text."""
        with self._lock:
            if self._used or self.cancel_event.is_set():
                return False
            if choice not in self.allowed_choices or (choice == "a" and not self.allow_permanent) or (choice == "s" and not self.allow_session):
                raise ValueError("Unsupported approval choice")
            self._responses.put_nowait((choice + "\n").encode())
            self._used = True
            return True


class _Tail:
    def __init__(self, limit: int):
        self.limit, self.total, self.data = limit, 0, bytearray()

    def append(self, data: bytes):
        self.total += len(data)
        self.data.extend(data)
        if len(self.data) > self.limit:
            del self.data[:-self.limit]

    def text(self):
        return self.data.decode("utf-8", "replace")


def _stop_group(proc, grace: float):
    # Do not stop at leader.poll(): its descendants may still hold both pipes.
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    until = time.monotonic() + grace
    while time.monotonic() < until:
        proc.poll()  # reap leader even when a descendant ignores TERM
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            break
        time.sleep(min(0.02, max(0, until - time.monotonic())))
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=5)


class HermesClient:
    def __init__(self, executable: str | Sequence[str] = "hermes", *,
                 profile: str = "default", toolsets: str = DEFAULT_TOOLSETS,
                 scratch_dir: str | Path | None = None, cwd: str | Path | None = None,
                 env: Mapping[str, str] | None = None, max_turns: int = 90,
                 skills: str = "", resume_session: str = "", yolo: bool = False,
                 accept_hooks: bool = False, soft_timeout: float = 180,
                 hard_timeout: float = 86400, heartbeat_interval: float = 180,
                 output_limit: int = 1024 * 1024, prompt_limit: int = 1024 * 1024,
                 terminate_grace: float = 2, drain_grace: float = 1,
                 interrupt_grace: float = 6):
        self.executable = [executable] if isinstance(executable, str) else list(executable)
        if not self.executable or any(not isinstance(x, str) or "\0" in x for x in self.executable):
            raise ValueError("Invalid executable")
        for value in (soft_timeout, hard_timeout, heartbeat_interval, terminate_grace, drain_grace, interrupt_grace):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("Timeouts must be finite positive seconds")
        if not profile or any("\0" in x for x in (profile, toolsets, skills, resume_session)):
            raise ValueError("Invalid launch fields")
        if output_limit < 1024 or prompt_limit < 1 or max_turns < 1:
            raise ValueError("Invalid resource limits")
        self.profile, self.toolsets = profile, toolsets
        self.scratch_dir = Path(scratch_dir) if scratch_dir else Path(tempfile.gettempdir())
        self.cwd, self.env = cwd, dict(os.environ if env is None else env)
        self.max_turns, self.skills, self.resume_session = max_turns, skills, resume_session
        self.yolo, self.accept_hooks = yolo, accept_hooks
        self.soft_timeout, self.hard_timeout, self.heartbeat_interval = soft_timeout, hard_timeout, heartbeat_interval
        self.output_limit, self.prompt_limit = output_limit, prompt_limit
        self.terminate_grace, self.drain_grace = terminate_grace, drain_grace
        self.interrupt_grace = interrupt_grace

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, **overrides):
        e = dict(os.environ if env is None else env)
        truth = lambda name: e.get(name, "0").lower() in {"1", "true", "yes", "on"}
        options: dict[str, Any] = dict(executable=e.get("HERMES_BIN", "hermes"), profile=e.get("HERMES_PROFILE", "default"),
                       toolsets=e.get("HERMES_TOOLSETS", DEFAULT_TOOLSETS), env=e,
                       cwd=e.get("HERMES_HOME_DIR"), scratch_dir=e.get("TMPDIR"),
                       max_turns=int(e.get("HERMES_MAX_TURNS", "90")), skills=e.get("HERMES_SKILLS", ""),
                       resume_session=e.get("TALK_HERMES_RESUME_SESSION") or e.get("HERMES_RESUME_SESSION") or e.get("HERMES_SESSION_ID", ""),
                       yolo=truth("HERMES_YOLO") and not truth("TALK_APPROVAL_PROMPTS"),
                       accept_hooks=truth("HERMES_ACCEPT_HOOKS"),
                       soft_timeout=float(e.get("TALK_BRIDGE_SOFT_TIMEOUT", "180")),
                       hard_timeout=float(e.get("TALK_BRIDGE_HARD_TIMEOUT", "86400")),
                       heartbeat_interval=float(e.get("TALK_BRIDGE_BACKGROUND_HEARTBEAT", "180")))
        if e.get("HERMES_HOME_DIR"):
            e["HOME"] = e["HERMES_HOME_DIR"]
        options.update(overrides)
        return cls(**options)

    def run(self, prompt: str, *, cancel_event: threading.Event | None = None,
            approval_callback: Callable[[ApprovalRequest], str | None] | None = None,
            progress_callback: Callable[[str, float], None] | None = None) -> HermesResult:
        if not isinstance(prompt, str) or not 0 < len(prompt.encode("utf-8")) <= self.prompt_limit:
            raise ValueError("Prompt must be nonempty and within prompt_limit")
        start = time.monotonic()
        cancel = cancel_event if cancel_event is not None else threading.Event()
        stop = threading.Event()
        responses, approvals, progress = queue.Queue(1), queue.Queue(1), queue.Queue(4)
        workers = []
        callback_errors = []

        def dispatch(q, callback, approval=False):
            while not stop.is_set():
                try:
                    item = q.get(timeout=0.05)
                except queue.Empty:
                    continue
                if stop.is_set():
                    return
                try:
                    answer = callback(item) if approval else callback(*item)
                    if approval and answer is not None:
                        item.respond(answer)
                except Exception:
                    if len(callback_errors) < 8:
                        callback_errors.append("approval" if approval else "progress")
                    if approval:
                        try:
                            item.respond("d")
                        except (ValueError, queue.Full):
                            pass

        for q, callback, is_approval in ((approvals, approval_callback, True), (progress, progress_callback, False)):
            if callback:
                t = threading.Thread(target=dispatch, args=(q, callback, is_approval), daemon=True, name="hermes-client-callback")
                t.start()
                workers.append(t)
        out, err = _Tail(self.output_limit), _Tail(self.output_limit)
        proc = None
        query_path = None
        selector = selectors.DefaultSelector()
        timed_out = cancelled = background = False
        diagnostic = ""
        scan = ""
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        pending_input = b""
        leader_exit = None
        interrupt_deadline = None
        sigint_sent = False
        group_stopped = False
        next_heartbeat = start + self.soft_timeout + self.heartbeat_interval

        def notify(kind, now):
            if progress_callback:
                try:
                    progress.put_nowait((kind, now - start))
                except queue.Full:
                    pass

        try:
            if cancel.is_set():
                cancelled = True
                return HermesResult(130, cancelled=True, diagnostic="cancelled_before_launch",
                                    cancel_requested=True, cancellation_confirmed=True)
            self.scratch_dir.mkdir(parents=True, exist_ok=True)
            fd, query_path = tempfile.mkstemp(prefix="hermes-query-", suffix=".txt", dir=self.scratch_dir)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                os.fchmod(handle.fileno(), 0o600)
                handle.write(prompt)
            cmd = self.executable + ["--profile", self.profile, "chat", "--query-file", query_path,
                                     "--oneshot", "--quiet", "--source", "tool", "--toolsets", self.toolsets,
                                     "--max-turns", str(self.max_turns)]
            if self.skills:
                cmd += ["--skills", self.skills]
            if self.resume_session:
                cmd += ["--resume", self.resume_session]
            if self.accept_hooks:
                cmd.append("--accept-hooks")
            if self.yolo and not approval_callback:
                cmd.append("--yolo")
            env = {**self.env, "TERM": "dumb", "NO_COLOR": "1", "PYTHONUNBUFFERED": "1",
                   "HERMES_YOLO_MODE": "1" if self.yolo and not approval_callback else "0"}
            proc = subprocess.Popen(cmd, cwd=self.cwd, env=env, stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0,
                                    start_new_session=True, shell=False)
            os.set_blocking(proc.stdin.fileno(), False)
            for pipe, target in ((proc.stdout, out), (proc.stderr, err)):
                os.set_blocking(pipe.fileno(), False)
                selector.register(pipe, selectors.EVENT_READ, target)
            while True:
                now = time.monotonic()
                if interrupt_deadline is None and (cancel.is_set() or now - start >= self.hard_timeout):
                    cancelled, timed_out = cancel.is_set(), not cancel.is_set()
                    # The classic native CLI routes this signal through its owned
                    # GatewayAgent.interrupt(). Signal the leader only; its tool
                    # cleanup must retain the chance to execute while we drain.
                    # This is a REQUEST, not an engine settlement acknowledgment.
                    stop.set()
                    try:
                        os.kill(proc.pid, signal.SIGINT)
                        sigint_sent = True
                    except ProcessLookupError:
                        pass
                    interrupt_deadline = now + self.interrupt_grace
                if interrupt_deadline is not None and now >= interrupt_deadline:
                    _stop_group(proc, self.terminate_grace)
                    group_stopped = True
                    break
                if not background and now - start >= self.soft_timeout:
                    background = True
                    notify("background", now)
                if background and now >= next_heartbeat:
                    notify("heartbeat", now)
                    next_heartbeat = now + self.heartbeat_interval
                if not pending_input:
                    try:
                        pending_input = responses.get_nowait()
                    except queue.Empty:
                        pass
                if pending_input:
                    try:
                        n = os.write(proc.stdin.fileno(), pending_input)
                        pending_input = pending_input[n:]
                    except BlockingIOError:
                        pass
                    except BrokenPipeError:
                        pending_input = b""
                for key, _ in selector.select(0.02):
                    chunk = os.read(key.fileobj.fileno(), 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    key.data.append(chunk)
                    if key.data is out:
                        scan = (scan + decoder.decode(chunk))[-16384:]
                        # Native prompts may omit the final newline and split markers.
                        idx = scan.rfind("DANGEROUS COMMAND:")
                        if idx >= 0 and re.search(r"Choice \[[^\]\r\n]{1,32}\]", scan[idx:]):
                            text, scan = scan[idx:], ""
                            req = ApprovalRequest.from_prompt(text, stop, responses)
                            if approval_callback:
                                try:
                                    approvals.put_nowait(req)
                                except queue.Full:
                                    diagnostic = "approval_callback_overflow"
                                    cancel.set()
                            else:
                                req.respond("d")
                if proc.poll() is not None:
                    if not selector.get_map():
                        break
                    if leader_exit is None:
                        leader_exit = now
                    elif now - leader_exit >= self.drain_grace:
                        diagnostic = "descendant_pipes_open"
                        _stop_group(proc, self.terminate_grace)
                        group_stopped = True
                        break
            if interrupt_deadline is not None and not group_stopped:
                # A gracefully exiting leader can leave children which closed
                # their inherited pipes; EOF is not process-group completion.
                _stop_group(proc, self.terminate_grace)
                group_stopped = True
            # Drain bytes already buffered after termination without waiting for EOF.
            for key in list(selector.get_map().values()):
                # A detached, escaped descendant is not allowed to extend this
                # final drain forever. Normal local pipe backlog is far smaller.
                for _ in range(64):
                    try:
                        chunk = os.read(key.fileobj.fileno(), 65536)
                    except BlockingIOError:
                        break
                    if not chunk:
                        break
                    key.data.append(chunk)
            proc.wait(timeout=5)
        except OSError as exc:
            diagnostic = "launch_or_io_error:" + type(exc).__name__
        finally:
            stop.set()
            if proc is not None:
                if proc.poll() is None:
                    _stop_group(proc, self.terminate_grace)
                for pipe in (proc.stdin, proc.stdout, proc.stderr):
                    pipe.close()
            selector.close()
            if query_path is not None:
                Path(query_path).unlink(missing_ok=True)
            for t in workers:
                t.join(timeout=0.2)
        stderr, stdout = err.text(), out.text()
        needs_review = bool(cancelled or timed_out or (proc is not None and diagnostic.startswith("launch_or_io_error")))
        if cancelled or timed_out:
            diagnostic = ("cancellation_unconfirmed: local CLI stopped; native SIGINT was only an interrupt request, "
                          "not an engine acknowledgment. Gateway-owned work may continue. "
                          "Keep this job needs_review, retain the room execution fence, and do not retry automatically.")
        elif proc is not None and (proc.returncode in {3, 130} or proc.returncode < 0):
            needs_review = True
            diagnostic = ("native_settlement_unconfirmed: signal death or exit 3/130 may mean the CLI detached while accepted "
                          "gateway work continues; inspect the exact owned admission before retrying.")
        if proc is not None and proc.returncode and any(marker in (stderr + stdout).lower() for marker in
                ("unrecognized arguments", "no such option", "unsupported gateway cli options", "invalid_params")):
            diagnostic = ("unsupported_cli: installed Hermes must support --query-file, --oneshot, --quiet, "
                          "--source tool and the selected profile/toolsets; inspect its help and launch-policy error. "
                          "No insecure argv fallback or credential/gateway changes were attempted.")
        return HermesResult(proc.returncode if proc is not None else 127, stdout, stderr, timed_out,
                            False, out.total > out.limit or err.total > err.limit,
                            proc.pid if proc else None, diagnostic, time.monotonic() - start, background,
                            {"stdout_bytes": out.total, "stderr_bytes": err.total,
                             "callback_errors": callback_errors[:8],
                             "callback_threads_alive": sum(t.is_alive() for t in workers),
                             "transport": "local_process_group", "gateway_work_cancelled": False,
                             "sigint_sent": sigint_sent, "local_process_stopped": proc is not None,
                             "cancel_requested": cancelled, "needs_review": needs_review,
                             "cancellation_state": "unconfirmed" if needs_review else "not_requested"},
                            cancel_requested=cancelled, needs_review=needs_review,
                            cancellation_confirmed=False)


def run_hermes(prompt: str, *, client: HermesClient | None = None, **kwargs) -> HermesResult:
    """Thin integration seam: launch configuration belongs on HermesClient."""
    return (client or HermesClient.from_env()).run(prompt, **kwargs)
