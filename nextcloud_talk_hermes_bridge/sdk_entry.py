"""Optional native SDK worker. JSONL on stdio; never starts a gateway.

Run via sdk_client, not as a CLI fallback. Routing/config in the start frame is
operator-owned; only prompt is user text. One process, one bounded attended run.
"""
from __future__ import annotations
import argparse
import contextlib
import json
import math
import os
from pathlib import Path
import secrets
import select
import sys
import threading
import time

MAX_FRAME = 1024 * 1024


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('Duplicate key')
        obj[key] = value
    return obj

BYPASS_ENV = ('HERMES_SINGLE_QUERY_SESSION', 'HERMES_CRON_SESSION', 'HERMES_YOLO_MODE', 'HERMES_ACCEPT_HOOKS')


def encode(frame):
    data = json.dumps(frame, ensure_ascii=False, allow_nan=False).encode('utf-8') + b'\n'
    if len(data) > MAX_FRAME:
        raise ValueError('Frame limit exceeded')
    return data


def read_frame(reader, timeout):
    """Unbuffered pipe reader, bounded bytes including unterminated frames."""
    deadline, data = time.monotonic() + timeout, bytearray()
    while len(data) < MAX_FRAME:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([reader], [], [], remaining)[0]:
            raise TimeoutError('Reply deadline')
        char = os.read(reader.fileno(), 1)
        if not char:
            raise EOFError('Reply channel closed')
        data.extend(char)
        if char == b'\n':
            frame = json.loads(data, object_pairs_hook=_unique_object,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Invalid number')))
            if not isinstance(frame, dict):
                raise ValueError('Object frame required')
            return frame
    raise ValueError('Frame limit exceeded')


class Channel:
    def __init__(self, reader, writer, binding, timeout=300):
        self.reader, self.writer = reader, writer
        self.binding = dict(binding)
        if set(self.binding) != {'run_id', 'actor_id', 'room_id'} or any(not isinstance(v, str) or not v or len(v) > 512 for v in self.binding.values()):
            raise ValueError('Trusted caller/run binding required')
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 86400:
            raise ValueError('Invalid callback deadline')
        self.timeout = timeout
        self.lock = threading.Lock()
        self.closed = False
        self.redact = lambda x: x

    def emit(self, frame):
        self.writer.write(encode({**frame, **self.binding}))
        self.writer.flush()

    def ask(self, kind, display):
        with self.lock:
            if self.closed:
                return None
            ident = secrets.token_hex(24)
            try:
                self.emit({'type': kind, 'id': ident, 'display': self.redact(display)})
                answer = read_frame(self.reader, self.timeout)
                if set(answer) != {'type', 'id', 'value', *self.binding} or answer.get('type') != 'response' or answer.get('id') != ident or any(answer.get(k) != v for k, v in self.binding.items()):
                    raise ValueError('Stale or foreign response')
                if not isinstance(answer['value'], str) or len(answer['value'].encode()) > MAX_FRAME // 2:
                    raise ValueError('Text response required')
                return answer['value']
            except (OSError, ValueError, RecursionError, EOFError, TimeoutError):
                self.closed = True
                return None

    def approval(self, command, description, **kwargs):
        return 'once' if self.ask('approval', str(description) + '\n' + str(command)) == 'once' else 'deny'

    def clarify(self, questions):
        answers = {}
        if not isinstance(questions, list) or not 1 <= len(questions) <= 100:
            return {'answers': {}, 'outcome': 'cancelled'}
        for question in questions:
            if not isinstance(question, dict):
                return {'answers': answers, 'outcome': 'cancelled'}
            qid = question.get('qid')
            if not isinstance(qid, str) or not qid or qid in answers:
                return {'answers': answers, 'outcome': 'cancelled'}
            display = str(question.get('question', ''))
            choices = question.get('choices') or question.get('choices_offered') or []
            if choices:
                display += '\nChoices: ' + '; '.join(str(x) for x in choices)
            value = self.ask('clarify', display)
            if not isinstance(value, str) or not value.strip():
                return {'answers': answers, 'outcome': 'timed_out'}
            answers[qid] = value
        return {'answers': answers, 'outcome': 'submitted'}


def run_native(options, prompt, channel):
    """Public native embedding API only. No predicate/resolver monkeypatches."""
    for key in ('budget', 'callback_timeout'):
        value = options.get(key, channel.timeout if key == 'callback_timeout' else None)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 < value <= 86400:
            raise ValueError('Finite execution and callback budgets required')
    home = Path(options['profile_home']).resolve(strict=True)
    root = Path(options['runtime_root']).resolve(strict=True)
    state = Path(options['state_home']).resolve()
    if state == home or home in state.parents or state in home.parents:
        raise ValueError('Use a separate SDK persistence home')
    if any(os.environ.get(k) for k in BYPASS_ENV):
        raise RuntimeError('Inherited unattended/bypass context refused')
    os.environ['HERMES_HOME'] = str(home)
    os.environ['HERMES_DISABLE_LAZY_INSTALLS'] = '1'
    for key, folder in (('HERMES_INSTALL_STATE_DIR', 'install-state'), ('HERMES_RUNTIME_DIR', 'tool-store')):
        os.environ[key] = str(state / folder)
    sys.path.insert(0, str(root))
    from dotenv import load_dotenv
    load_dotenv(home / '.env', override=False)
    if any(os.environ.get(k) for k in BYPASS_ENV):
        raise RuntimeError('Profile unattended/bypass context refused')
    from hermes_cli.config import load_config
    from hermes_cli.runtime_provider import resolve_runtime_provider
    from hermes_cli.personality import resolve_ephemeral_system_prompt
    from hermes_constants import resolve_reasoning_config
    from agent.skill_commands import build_preloaded_skills_prompt
    from gateway.session_context import declare_stateless_channel, async_delivery_supported
    from tools.approval_context import set_hermes_interactive_context, reset_hermes_interactive_context
    from tools.terminal_tool import set_approval_callback
    from agent.redact import redact_approval_display
    from persistence_assembly import open_persistence, profile_scope
    from run_agent import AIAgent
    cfg = load_config()
    if (cfg.get('approvals') or {}).get('mode', 'manual') not in ('manual', 'smart'):
        raise RuntimeError('SDK callback transport refuses bypass approval mode')
    preload, loaded, missing = build_preloaded_skills_prompt(options.get('skills', []))
    if missing:
        raise RuntimeError('Required skills missing or disabled')
    model = cfg.get('model') or {}
    if isinstance(model, str):
        model = {'default': model}
    runtime = resolve_runtime_provider(requested=model.get('provider', 'auto'), target_model=model.get('default'))
    selected = options.get('toolsets')
    if selected is None:
        selected = (cfg.get('platform_toolsets') or {}).get('tool', cfg.get('toolsets'))
    if selected is None or not isinstance(selected, list) or any(not isinstance(x, str) for x in selected):
        raise ValueError('Explicit toolsets or tool platform toolsets required')
    agent_cfg = cfg.get('agent') or {}
    turns = options.get('max_turns')
    if turns is None:
        turns = agent_cfg.get('max_turns', 90)
    if type(turns) is not int or not 0 < turns <= 10000:
        raise ValueError('Finite turn limit required')
    declare_stateless_channel()
    if async_delivery_supported():
        raise RuntimeError('Runtime lacks joined stateless delegation')
    channel.redact = redact_approval_display
    token = set_hermes_interactive_context(True)
    set_approval_callback(channel.approval)
    store = agent = None
    try:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        store = open_persistence(profile_scope(home=state), eager=True)
        kwargs = {k: runtime.get(k) for k in ('provider', 'api_key', 'base_url', 'api_mode', 'credential_pool', 'requested_provider')}
        persona = resolve_ephemeral_system_prompt(cfg)
        extra = '\n\n'.join(x for x in (persona, options.get('system_prompt', ''), preload) if x)
        agent = AIAgent(model=model.get('default', ''), **kwargs,
            enabled_toolsets=selected, disabled_toolsets=agent_cfg.get('disabled_toolsets'),
            max_iterations=turns, run_budget_seconds=options['budget'],
            reasoning_config=resolve_reasoning_config(cfg, model.get('default', '')), quiet_mode=True, tool_progress_mode='off',
            ephemeral_system_prompt=extra or None, clarify_callback=channel.clarify,
            # Conversation persistence is isolated under state_home. Never load
            # shared profile memory, identity, cwd context, or background review.
            session_db=store, persistence=store, platform='tool', load_soul_identity=False,
            skip_context_files=True, skip_memory=True, skip_background_review=True,
            user_id=channel.binding['actor_id'], chat_id=channel.binding['room_id'],
            cwd=options.get('cwd') or (cfg.get('terminal') or {}).get('cwd') or str(home))
        result = agent.run_conversation(user_message=prompt, conversation_history=[])
        text = result.get('final_response', '')
        code = 0 if text and not result.get('failed') else 1
        agent.close()
        agent = None
        channel.emit({'type': 'result', 'exit_code': code, 'text': text if code == 0 else ''})
        return code
    finally:
        try:
            if agent is not None:
                agent.close()
        finally:
            try:
                if store is not None:
                    store.close()
            finally:
                set_approval_callback(None)
                reset_hermes_interactive_context(token)


def main():
    parser = argparse.ArgumentParser()
    parser.parse_args()
    wire_in, wire_out = sys.stdin.buffer, sys.stdout.buffer
    channel = None
    try:
        start = read_frame(wire_in, 10)
        if set(start) != {'type', 'binding', 'options', 'prompt'} or start['type'] != 'start' or not isinstance(start['prompt'], str):
            raise ValueError('Invalid start frame')
        options = start['options']
        if not isinstance(options, dict) or not start['prompt']:
            raise ValueError('Invalid start options')
        for key in ('budget', 'callback_timeout'):
            value = options[key]
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or not 0 < value <= 86400:
                raise ValueError('Invalid deadline')
        channel = Channel(wire_in, wire_out, start['binding'], options['callback_timeout'])
        # OS-level redirects catch native libraries/subprocess diagnostics too.
        # Protocol retains its private duplicate; diagnostics are never buffered/logged.
        wire_copy = os.fdopen(os.dup(wire_out.fileno()), 'wb', buffering=0)
        channel.writer = wire_copy
        try:
            with open(os.devnull, 'w') as sink:
                os.dup2(sink.fileno(), 1)
                os.dup2(sink.fileno(), 2)
                try:
                    return run_native(options, start['prompt'], channel)
                except Exception:
                    channel.emit({'type': 'result', 'exit_code': 1, 'text': '', 'error': 'sdk_unavailable'})
                    return 1
        finally:
            wire_copy.close()
    except Exception:
        if channel is not None:
            try:
                channel.emit({'type': 'result', 'exit_code': 1, 'text': '', 'error': 'sdk_unavailable'})
            except (OSError, ValueError):
                pass
        return 1


if __name__ == '__main__':
    sys.exit(main())
