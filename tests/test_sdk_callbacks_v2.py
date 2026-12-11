"""Offline contract tests: no credentials, gateways, model or live Talk calls."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from tempfile import TemporaryDirectory

from nextcloud_talk_hermes_bridge.sdk_client import Binding, CallbackRequest, SDKClient
from nextcloud_talk_hermes_bridge.sdk_entry import Channel, MAX_FRAME, encode, run_native


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.r, self.w = os.pipe()
        self.reader = os.fdopen(self.r, 'rb', buffering=0)
        self.writer = os.fdopen(self.w, 'wb', buffering=0)
        self.wire = io.BytesIO()
        self.binding = dict(run_id='run', room_id='room', actor_id='actor')
        self.channel = Channel(self.reader, self.wire, self.binding, timeout=.1)

    def tearDown(self):
        self.reader.close()
        self.writer.close()

    def reply(self, **changes):
        frame = json.loads(self.wire.getvalue().splitlines()[-1])
        answer = {'type': 'response', 'id': frame['id'], 'value': 'once', **self.binding, **changes}
        self.writer.write(encode(answer))

    def ask(self, changes=None, clarify=False):
        result = []
        thread = threading.Thread(target=lambda: result.append(self.channel.clarify([{'qid': 'q1', 'question': 'Which?'}]) if clarify else self.channel.approval('fixture', 'non-executing')))
        thread.start()
        deadline = time.monotonic() + 1
        while not self.wire.getvalue() and time.monotonic() < deadline:
            time.sleep(.001)
        if changes is not None:
            self.reply(**changes)
        thread.join(1)
        self.assertFalse(thread.is_alive())
        return result[0]

    def test_approval_waits_and_once(self):
        self.assertEqual(self.ask({}), 'once')

    def test_clarification_actually_awaits_answer(self):
        self.assertEqual(self.ask({'value': 'blue'}, clarify=True), {'answers': {'q1': 'blue'}, 'outcome': 'submitted'})

    def test_cross_actor_denied(self):
        self.assertEqual(self.ask({'actor_id': 'foreign'}), 'deny')

    def test_cross_room_denied(self):
        self.assertEqual(self.ask({'room_id': 'foreign'}), 'deny')

    def test_stale_run_denied(self):
        self.assertEqual(self.ask({'run_id': 'old'}), 'deny')

    def test_wrong_request_denied(self):
        self.assertEqual(self.ask({'id': 'old'}), 'deny')

    def test_persistent_grants_denied(self):
        self.assertEqual(self.ask({'value': 'always'}), 'deny')

    def test_timeout_denies(self):
        self.assertEqual(self.ask(), 'deny')
        self.assertTrue(self.channel.closed)

    def test_eof_denies(self):
        self.writer.close()
        self.assertEqual(self.ask(), 'deny')

    def test_frame_bound(self):
        with self.assertRaises(ValueError):
            encode({'value': 'x' * MAX_FRAME})

    def test_callback_response_single_use(self):
        frames = []
        request = CallbackRequest('approval', 'request', 'fixture', Binding(**self.binding), threading.Event(), frames.append)
        self.assertTrue(request.respond('once'))
        self.assertFalse(request.respond('once'))
        self.assertEqual(len(frames), 1)

    def test_native_requires_finite_budget_before_loading_runtime(self):
        for budget in (None, True, 0, float('inf'), '5'):
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                run_native({'budget': budget}, 'fixture', self.channel)

    def test_native_rejects_overlapping_persistence_home(self):
        with TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            home = Path(tmp) / 'profile'
            home.mkdir()
            for state in (home, home / 'state', home.parent):
                with self.subTest(state=state), self.assertRaises(ValueError):
                    run_native(dict(budget=1, profile_home=str(home), runtime_root=tmp,
                                    state_home=str(state)), 'fixture', self.channel)

    def test_non_string_response_denied(self):
        self.assertEqual(self.ask({'value': {'unexpected': 'object'}}), 'deny')
        self.assertTrue(self.channel.closed)

    def test_boolean_deadline_rejected(self):
        with self.assertRaises(ValueError):
            Channel(self.reader, self.wire, self.binding, timeout=True)

    def test_malformed_questions_fail_closed(self):
        for questions in (None, {}, [None], [{'qid': ''}], []):
            self.assertEqual(self.channel.clarify(questions)['outcome'], 'cancelled')


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=os.environ.get('TMPDIR'))
        self.home = Path(self.tmp.name)
        self.binding = Binding('run', 'actor', 'room')
        self.env = {'HOME': str(self.home), 'HERMES_HOME': str(self.home / 'profile'), 'PATH': os.environ.get('PATH', '')}

    def tearDown(self):
        self.tmp.cleanup()

    def client(self, script, **kwargs):
        entry = self.home / 'fixture.py'
        entry.write_text(script)
        return SDKClient(sys.executable, runtime_root=self.home, profile_home=self.home,
            state_home=self.home / 'state', toolsets=[], env=self.env, entry_path=entry,
            hard_timeout=kwargs.pop('hard_timeout', 3), **kwargs)

    def test_real_subprocess_roundtrip(self):
        script = '''import sys,json
s=json.loads(sys.stdin.readline()); b=s['binding']
for kind in ('clarify','approval'):
 print(json.dumps(dict(type=kind,id=kind*8,display='fixture',**b)),flush=True)
 r=json.loads(sys.stdin.readline())
 assert r['value']==('blue' if kind=='clarify' else 'once')
print(json.dumps(dict(type='result',exit_code=0,text='completed',**b)),flush=True)
'''
        requests = []
        def callback(request):
            requests.append(request)
            return 'blue' if request.kind == 'clarify' else 'once'
        result = self.client(script).run('private prompt', binding=self.binding, callback=callback)
        self.assertEqual(result.returncode, 0, result)
        self.assertEqual(result.stdout, 'completed')
        self.assertEqual([r.kind for r in requests], ['clarify', 'approval'])

    def test_foreign_frame(self):
        result = self.client("import json; print(json.dumps({'type':'result','exit_code':0,'text':'spoof'}))").run('x', binding=self.binding)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')

    def test_both_pipes_drained_and_bounded(self):
        script = "import sys; sys.stderr.write('x'*2000000); sys.stderr.flush(); sys.stdout.write('x'*1100000); sys.stdout.flush()"
        result = self.client(script).run('x', binding=self.binding)
        self.assertEqual(result.diagnostic, 'sdk_protocol_error')
        self.assertEqual(result.stderr, '')
        self.assertFalse(result.timed_out)

    def test_timeout_stops_worker(self):
        result = self.client('import time; time.sleep(10)', hard_timeout=.1).run('x', binding=self.binding)
        self.assertTrue(result.timed_out)
        self.assertTrue(result.needs_review)
        self.assertLess(result.elapsed, 2)
        assert result.pid is not None
        with self.assertRaises(ProcessLookupError):
            os.kill(result.pid, 0)

    def test_cancel_never_claims_settlement(self):
        cancel = threading.Event()
        cancel.set()
        result = self.client('import time; time.sleep(10)').run('x', binding=self.binding, cancel_event=cancel)
        self.assertTrue(result.cancel_requested)
        self.assertFalse(result.cancellation_confirmed)

    def test_result_required(self):
        result = self.client('pass').run('x', binding=self.binding)
        self.assertNotEqual(result.returncode, 0)

    def test_no_prompt_in_argv(self):
        script = '''import sys,json
s=json.loads(sys.stdin.readline()); assert s['prompt'] not in ' '.join(sys.argv)
print(json.dumps(dict(type='result',exit_code=0,text='ok',**s['binding'])))
'''
        self.assertEqual(self.client(script).run('unique secret prompt', binding=self.binding).stdout, 'ok')

    def test_real_entry_import_failure_is_explicit(self):
        result = SDKClient(sys.executable, runtime_root=self.home, profile_home=self.home,
            state_home=self.home / 'state', toolsets=[], env=self.env, hard_timeout=3).run('x', binding=self.binding)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')

    def test_malformed_frames_fail_closed(self):
        payloads = [
            '{"type":"result","run_id":"run","actor_id":"actor","room_id":"room","exit_code":false,"text":"bad"}',
            '{"type":"result","run_id":"run","actor_id":"actor","room_id":"room","exit_code":0,"text":"bad","text":"override"}',
            '{"type":"result","run_id":"run","actor_id":"actor","room_id":"room","exit_code":0,"text":NaN}',
            '[' * 2000 + '0' + ']' * 2000,
        ]
        for payload in payloads:
            with self.subTest(payload=payload[:80]):
                result = self.client('print(' + repr(payload) + ',flush=True)').run('x', binding=self.binding)
                self.assertEqual(result.diagnostic, 'sdk_protocol_error')
                self.assertEqual(result.stdout, '')

    def test_launch_failure_is_explicit(self):
        client = self.client('pass')
        client.python = str(self.home / 'missing-python')
        self.assertEqual(client.run('x', binding=self.binding).diagnostic, 'sdk_unavailable')

    def test_invalid_configuration_types(self):
        for kwargs in (dict(hard_timeout=True), dict(callback_timeout='5'), dict(max_turns=0),
                       dict(max_turns=True), dict(skills='foo'), dict(system_prompt=[])):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.client('pass', **kwargs)

    def test_callback_deadline_cancels_cooperative_waiter(self):
        script = """import sys,json,time
s=json.loads(sys.stdin.readline())
print(json.dumps(dict(type='clarify',id='clarify-0000000001',display='Which?',**s['binding'])),flush=True)
time.sleep(10)
"""
        stopped = threading.Event()
        def callback(request):
            request.cancel_event.wait(2)
            stopped.set()
            return 'late'
        result = self.client(script, callback_timeout=.05).run('x', binding=self.binding, callback=callback)
        self.assertEqual(result.diagnostic, 'callback_timeout')
        self.assertTrue(result.timed_out)
        self.assertTrue(stopped.wait(1))

    def test_overlapping_callbacks_rejected(self):
        script = """import sys,json,time
s=json.loads(sys.stdin.readline())
for i in range(2):
 print(json.dumps(dict(type='clarify',id='clarify-000000000'+str(i),display='Which?',**s['binding'])),flush=True)
time.sleep(10)
"""
        result = self.client(script).run('x', binding=self.binding,
            callback=lambda request: request.cancel_event.wait(1) and None)
        self.assertEqual(result.diagnostic, 'sdk_protocol_error')


class NativeContractTests(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('HERMES_SDK_NATIVE_ROOT') and os.environ.get('HERMES_SDK_NATIVE_PYTHON'), 'Optional native runtime not selected')
    def test_native_clarify_approval_and_joined_delegation(self):
        # Only child execution/provider work is mocked. Native callback validation,
        # approval policy, dispatch/join and completed result assembly stay real.
        script = r'''
import io,json,os,sys,time
from unittest.mock import MagicMock,patch
sys.path.insert(0,sys.argv[1]); sys.path.insert(0,sys.argv[2])
from nextcloud_talk_hermes_bridge.sdk_entry import Channel
from gateway.session_context import declare_stateless_channel,async_delivery_supported
from tools.approval_context import set_hermes_interactive_context,reset_hermes_interactive_context
from tools.approval import request_tool_approval
from tools.clarify_tool import clarify_tool
from tools.delegate_tool_dispatch import _resolve_async_wake_sid
from tools import delegate_tool as dt
r,w=os.pipe(); reader=os.fdopen(r,'rb',buffering=0)
binding=dict(run_id='run',actor_id='actor',room_id='room')
class Replies:
 def write(self,data):
  f=json.loads(data)
  os.write(w,(json.dumps(dict(type='response',id=f['id'],value='once' if f['type']=='approval' else 'blue',**binding))+'\n').encode())
 def flush(self):pass
channel=Channel(reader,Replies(),binding,1)
declare_stateless_channel()
assert not async_delivery_supported()
assert _resolve_async_wake_sid('bound-but-no-wake',False,False) is None
token=set_hermes_interactive_context(True)
try:
 assert request_tool_approval('non_executing_fixture','fixture',approval_callback=channel.approval)['approved'] is True
 answer=json.loads(clarify_tool([dict(question='Pick a color',choices=['blue','red'])],callback=channel.clarify))
 assert 'blue' in json.dumps(answer) and 'submitted' in json.dumps(answer),answer
 for key in ('HERMES_SINGLE_QUERY_SESSION','HERMES_CRON_SESSION'):
  with patch.dict(os.environ,{key:'1'}):
   assert not request_tool_approval('unattended_fixture','fixture',approval_callback=lambda *a,**k: (_ for _ in ()).throw(AssertionError('must not prompt')))['approved']
 parent=MagicMock(); parent._delegate_depth=0; parent.session_id='parent'; parent._interrupt_requested=False
 parent._active_children=[]; parent._active_children_lock=None; parent._oneshot_session=False; parent.tools=[]
 completed=[]
 def build_child(**kwargs):
  child=MagicMock();child._delegate_role='leaf';child._subagent_id='child';return child
 def run_child(task_index,goal,**kwargs):
  time.sleep(.03);completed.append(goal)
  return dict(task_index=task_index,status='completed',summary='child actually completed',api_calls=0,duration_seconds=.03,model='fixture',exit_reason='completed')
 creds=dict.fromkeys(('provider','base_url','api_key','api_mode','command','args'),None);creds['model']='fixture'
 with patch.object(dt,'_build_child_agent',side_effect=build_child), patch.object(dt,'_run_single_child',side_effect=run_child), patch('tools.delegate_tool_routes._resolve_delegation_credentials',return_value=creds):
  result=json.loads(dt.delegate_task(goal='bounded fixture',background=True,parent_agent=parent))
 assert completed==['bounded fixture'],result
 assert result['results'][0]['status']=='completed',result
 assert result['results'][0]['summary']=='child actually completed',result
 # Real AIAgent initialization/persistence/close, with ONLY the conversation
 # provider turn stubbed out. This must not contact a gateway or provider.
 from pathlib import Path
 home=Path(os.environ['HERMES_HOME']);home.mkdir(parents=True,exist_ok=True)
 (home/'config.yaml').write_text('model:\n  default: openai/gpt-4.1-mini\n  provider: openrouter\nmemory:\n  memory_enabled: false\n  user_profile_enabled: false\napprovals:\n  mode: manual\n')
 os.environ['OPENROUTER_API_KEY']='offline-fixture-not-a-credential'
 from nextcloud_talk_hermes_bridge.sdk_entry import run_native
 from run_agent import AIAgent
 output=io.BytesIO(); sdk_channel=Channel(reader,output,binding,1)
 options=dict(profile_home=str(home),runtime_root=sys.argv[1],state_home=str(home.parent/'sdk-state'),toolsets=[],skills=[],max_turns=2,budget=3)
 with patch.object(AIAgent,'run_conversation',return_value={'final_response':'offline embedding proof'}), patch('run_agent.AIAgent', wraps=AIAgent) as constructor:
  assert run_native(options,'offline fixture',sdk_channel)==0
  kwargs=constructor.call_args.kwargs
  assert kwargs['skip_memory'] and kwargs['skip_background_review'] and kwargs['skip_context_files']
  assert kwargs['load_soul_identity'] is False
 for invalid_turns in (0,False,-1):
  options['max_turns']=invalid_turns
  try:
   run_native(options,'offline fixture',sdk_channel)
  except ValueError:
   pass
  else:
   raise AssertionError('non-finite/invalid turn configuration accepted')
 assert json.loads(output.getvalue())['text']=='offline embedding proof'
 print('NATIVE_CONTRACT_OK')
finally:
 reset_hermes_interactive_context(token); reader.close();os.close(w)
'''
        with TemporaryDirectory(dir=os.environ.get('TMPDIR')) as home:
            env = {'PATH': os.environ.get('PATH', ''), 'HOME': home, 'HERMES_HOME': home + '/profile',
                   'HERMES_DISABLE_LAZY_INSTALLS': '1', 'HERMES_INSTALL_STATE_DIR': home + '/installs',
                   'HERMES_RUNTIME_DIR': home + '/tools', 'TMPDIR': home}
            proc = subprocess.run([os.environ['HERMES_SDK_NATIVE_PYTHON'], '-c', script,
                os.environ['HERMES_SDK_NATIVE_ROOT'], str(Path(__file__).resolve().parents[1])],
                env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stdout[-2000:] + proc.stderr[-2000:])
            self.assertIn('NATIVE_CONTRACT_OK', proc.stdout)


if __name__ == '__main__':
    unittest.main()
