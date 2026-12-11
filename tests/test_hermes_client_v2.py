"""Offline mock-Hermes Python fixtures, NOT live provider/gateway proof."""
import json
import os
import queue
from pathlib import Path
import signal
import sys
import tempfile
import threading
import time
import unittest

from nextcloud_talk_hermes_bridge.hermes_client import ApprovalRequest, HermesClient, run_hermes


class HermesClientTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="client-v2-", dir=os.environ.get("TMPDIR"))
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def client(self, program, **kwargs):
        script = self.root / "mock_hermes.py"
        script.write_text(program, encoding="utf-8")
        return HermesClient([sys.executable, str(script)], scratch_dir=self.root,
                            env={"PATH": os.environ.get("PATH", ""), "HOME": str(self.root)},
                            hard_timeout=kwargs.pop("hard_timeout", 5),
                            terminate_grace=0.1, drain_grace=0.1,
                            interrupt_grace=kwargs.pop("interrupt_grace", .1), **kwargs)

    def assert_clean(self):
        self.assertEqual(list(self.root.glob("hermes-query-*")), [])

    def test_private_query_verbatim_and_explicit_arguments(self):
        client = self.client('''import json,os,pathlib,stat,sys
p=pathlib.Path(sys.argv[sys.argv.index('--query-file')+1])
print(json.dumps({'argv':sys.argv[1:],'mode':stat.S_IMODE(p.stat().st_mode),'prompt':p.read_text(),'yolo':os.getenv('HERMES_YOLO_MODE')}))
''', toolsets="", profile="fixture", skills="one,two", resume_session="saved", max_turns=12)
        prompt = "private fixture $(touch never) `nothing` \"utf8 é\"\nline2"
        result = run_hermes(prompt, client=client)
        self.assertEqual(result.returncode, 0)
        data = json.loads(result.stdout)
        args = data["argv"]
        self.assertEqual(data["prompt"], prompt)
        self.assertEqual(data["mode"], 0o600)
        self.assertNotIn(prompt, args)
        self.assertEqual(args[args.index("--source") + 1], "tool")
        self.assertEqual(args[args.index("--toolsets") + 1], "")
        self.assertEqual(args[args.index("--profile") + 1], "fixture")
        for flag in ("--oneshot", "--quiet", "--skills", "--resume"):
            self.assertIn(flag, args)
        self.assertNotIn("--yolo", args)
        self.assertNotIn("--accept-hooks", args)
        self.assertEqual(data["yolo"], "0")
        self.assert_clean()

    def test_explicit_operator_flags_preserved(self):
        client = self.client("import sys; print(' '.join(sys.argv[1:]))", yolo=True, accept_hooks=True)
        result = client.run("fixture")
        self.assertIn("--yolo", result.stdout)
        self.assertIn("--accept-hooks", result.stdout)
        self.assert_clean()

    def test_env_limits_and_defaults(self):
        c = HermesClient.from_env({})
        self.assertFalse(c.yolo)
        self.assertFalse(c.accept_hooks)
        self.assertEqual((c.soft_timeout,c.hard_timeout,c.heartbeat_interval), (180,86400,180))
        c = HermesClient.from_env({"HERMES_YOLO":"1", "HERMES_ACCEPT_HOOKS":"yes", "HERMES_TOOLSETS":"", "TALK_BRIDGE_HARD_TIMEOUT":"90000"})
        self.assertTrue(c.yolo)
        self.assertTrue(c.accept_hooks)
        self.assertEqual(c.hard_timeout, 90000)
        self.assertEqual(c.toolsets, "")
        self.assertFalse(HermesClient.from_env({"HERMES_YOLO":"1", "TALK_APPROVAL_PROMPTS":"1"}).yolo)

    def test_two_megabytes_each_pipe_no_newlines_bounded(self):
        c = self.client('''import os,threading
n=2*1024*1024
def emit(fd,b):
 for _ in range(n//8192): os.write(fd,b*8192)
t=threading.Thread(target=emit,args=(2,b'e')); t.start()
emit(1,b'o'); t.join(); os.write(1,b'FINAL_ANSWER')
''', output_limit=32768)
        r = c.run("fixture")
        self.assertEqual(r.returncode, 0)
        self.assertTrue(r.truncated)
        self.assertTrue(r.stdout.endswith("FINAL_ANSWER"))
        self.assertLessEqual(len(r.stdout.encode()), 32768)
        self.assertLessEqual(len(r.stderr.encode()), 32768)
        self.assertGreaterEqual(r.metadata["stdout_bytes"], 2*1024*1024)
        self.assertEqual(r.metadata["stderr_bytes"], 2*1024*1024)
        self.assert_clean()

    def test_soft_timeout_keeps_final_answer_and_heartbeats(self):
        events = []
        c = self.client("import time; time.sleep(.2); print('LATE_FINAL')", soft_timeout=.03, heartbeat_interval=.03)
        r = c.run("fixture", progress_callback=lambda kind, elapsed: events.append(kind))
        self.assertFalse(r.timed_out)
        self.assertTrue(r.background_notice_sent)
        self.assertIn("LATE_FINAL", r.stdout)
        self.assertIn("background", events)
        self.assertIn("heartbeat", events)
        self.assertEqual(r.metadata["callback_threads_alive"], 0)

    def test_approval_wait_does_not_block_flood_and_stdin_preserved(self):
        c = self.client('''import os,sys,time
os.write(1,b'DANGEROUS COM'); time.sleep(.03)
os.write(1,b'MAND: fixture\\nChoice [o] [d] ')
time.sleep(.03)
for _ in range(256):
 os.write(1,b'x'*8192); os.write(2,b'y'*8192)
print('NATIVE_CHOICE='+sys.stdin.readline().strip())
''', output_limit=32768, yolo=True)
        called = []
        def approve(req):
            called.append(req.prompt)
            req.cancel_event.wait(.25)
            return "o"
        r = c.run("fixture", approval_callback=approve)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(len(called), 1)
        self.assertIn("NATIVE_CHOICE=o", r.stdout)
        self.assertGreaterEqual(r.metadata["stderr_bytes"], 2*1024*1024)
        self.assertEqual(r.metadata["callback_threads_alive"], 0)
        self.assert_clean()

    def test_missing_approval_callback_denies(self):
        r = self.client("import sys; print('DANGEROUS COMMAND: fixture Choice [o] [d] ',flush=True); print('CHOICE='+sys.stdin.readline().strip())").run("fixture")
        self.assertIn("CHOICE=d", r.stdout)

    def test_callback_exception_denies(self):
        def bad(req):
            raise RuntimeError("fixture failure")
        r = self.client("import sys; print('DANGEROUS COMMAND: fixture Choice [o] [d] ',flush=True); print('CHOICE='+sys.stdin.readline().strip())").run("fixture", approval_callback=bad)
        self.assertIn("CHOICE=d", r.stdout)
        self.assertEqual(r.metadata["callback_errors"], ["approval"])

    def test_hard_timeout_cleanup_and_reap(self):
        c = self.client("import signal,time; signal.signal(signal.SIGINT,signal.SIG_IGN); signal.signal(signal.SIGTERM,signal.SIG_IGN); print('START',flush=True); time.sleep(60)", hard_timeout=.15)
        r = c.run("fixture")
        self.assertTrue(r.timed_out)
        self.assertEqual(r.returncode, -signal.SIGKILL)
        with self.assertRaises(ProcessLookupError):
            os.kill(r.pid, 0)
        self.assert_clean()

    def test_cancel_process_group_with_grandchild_ignoring_term(self):
        pidfile = self.root / "grandchild.pid"
        program = '''import subprocess,sys,time,signal,pathlib
signal.signal(signal.SIGTERM,signal.SIG_IGN)
signal.signal(signal.SIGINT,signal.SIG_IGN)
p=subprocess.Popen([sys.executable,'-c','import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)'])
pathlib.Path(%r).write_text(str(p.pid))
print('READY',flush=True)
time.sleep(60)
''' % str(pidfile)
        cancel = threading.Event()
        def trigger():
            deadline = time.monotonic() + 2
            while not pidfile.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            time.sleep(.08)
            cancel.set()
        thread = threading.Thread(target=trigger)
        thread.start()
        r = self.client(program).run("fixture", cancel_event=cancel)
        thread.join()
        self.assertFalse(r.cancelled)
        self.assertTrue(r.cancel_requested)
        self.assertTrue(r.needs_review)
        self.assertFalse(r.timed_out)
        self.assertEqual(r.returncode, -signal.SIGKILL)
        pid = int(pidfile.read_text())
        stat = Path('/proc') / str(pid) / 'stat'
        # SIGKILL delivery to a descendant is asynchronous to leader.wait().
        until = time.monotonic() + 1
        while stat.exists() and time.monotonic() < until:
            try:
                if stat.read_text().split()[2] == 'Z':
                    break
            except FileNotFoundError:
                break
            time.sleep(.01)
        if stat.exists():
            self.assertEqual(stat.read_text().split()[2], 'Z', 'grandchild must not remain running')
        with self.assertRaises(ProcessLookupError):
            os.kill(r.pid, 0)
        self.assert_clean()

    def test_cancel_while_approval_callback_waits_cooperatively(self):
        entered = threading.Event()
        cancel = threading.Event()
        def approve(req):
            entered.set()
            req.cancel_event.wait(2)
            self.assertFalse(req.respond("o"))
        def trigger():
            entered.wait(2)
            cancel.set()
        thread = threading.Thread(target=trigger)
        thread.start()
        r = self.client("import time; print('DANGEROUS COMMAND: fixture Choice [o] [d] ',flush=True); time.sleep(60)").run("fixture", approval_callback=approve, cancel_event=cancel)
        thread.join()
        self.assertFalse(r.cancelled)
        self.assertTrue(r.cancel_requested)
        self.assertTrue(r.needs_review)
        self.assertEqual(r.metadata['callback_threads_alive'], 0)
        self.assert_clean()

    def test_failure_preserves_returncode_and_diagnostics(self):
        r = self.client("import sys; print('out'); print('fixture error',file=sys.stderr); sys.exit(7)").run("fixture")
        self.assertEqual(r.returncode, 7)
        self.assertIn("fixture error", r.stderr)
        self.assert_clean()

    def test_unsupported_cli_actionable_no_fallback(self):
        r = self.client("import sys; print('error: unrecognized arguments: --query-file',file=sys.stderr); sys.exit(2)").run("fixture")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.diagnostic.startswith("unsupported_cli:"))
        self.assertIn("No insecure argv fallback", r.diagnostic)
        self.assert_clean()

    def test_spawn_failure_cleans_query(self):
        c = HermesClient(str(self.root / 'nonexistent'), scratch_dir=self.root)
        r = c.run("fixture")
        self.assertEqual(r.returncode, 127)
        self.assertIn("FileNotFoundError", r.diagnostic)
        self.assert_clean()

    def test_pre_cancel_does_not_spawn_or_write(self):
        cancel = threading.Event()
        cancel.set()
        r = self.client("raise Exception('must not execute')").run("fixture", cancel_event=cancel)
        self.assertTrue(r.cancelled)
        self.assertIsNone(r.pid)
        self.assert_clean()

    def test_leader_exit_descendant_holds_pipes_does_not_hang(self):
        r = self.client("import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); print('FINAL',flush=True)").run("fixture")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.diagnostic, 'descendant_pipes_open')
        self.assertIn('FINAL', r.stdout)
        self.assertLess(r.elapsed, 2)
        self.assert_clean()

    def test_validation_before_prompt_file(self):
        c = self.client("pass", prompt_limit=3)
        for text in ("", "long", "éé"):
            with self.assertRaises(ValueError):
                c.run(text)
        with self.assertRaises(ValueError):
            HermesClient(hard_timeout=float('nan'))
        self.assert_clean()

    def test_native_advertised_approval_scopes_and_single_use(self):
        for menu, expected in (("[o/s/a/D]", {"o", "s", "a", "d"}),
                               ("[o/s/D]", {"o", "s", "d"}),
                               ("[o/D]", {"o", "d"}),
                               ("[o] [s] [a] [d]", {"o", "s", "a", "d"})):
            with self.subTest(menu=menu):
                responses = queue.Queue(1)
                req = ApprovalRequest.from_prompt("DANGEROUS COMMAND: echo [a] [s]\nChoice " + menu + ": [a] ignored", threading.Event(), responses)
                self.assertEqual(req.allowed_choices, expected)
                self.assertEqual(req.allow_session, "s" in expected)
                self.assertEqual(req.allow_permanent, "a" in expected)
                self.assertEqual(req.native_choices.get("session"), "s" if "s" in expected else None)
                for choice in {"o", "s", "a", "d"} - expected:
                    with self.assertRaises(ValueError):
                        req.respond(choice)
                self.assertTrue(req.respond("o"))
                self.assertFalse(req.respond("d"))
                self.assertEqual(responses.get_nowait(), b'o\n')

    def test_native_session_and_always_stdin_preserved(self):
        for choice, menu in (("s", "o/s/D"), ("a", "o/s/a/D")):
            with self.subTest(choice=choice):
                seen = []
                def approve(req):
                    seen.append(req)
                    return choice
                program = "import sys,time; sys.stdout.write('DANGEROUS COMMAND: fixture\\nChoice [o/'); sys.stdout.flush(); time.sleep(.03); print(%r,flush=True); print('CHOICE='+sys.stdin.readline().strip())" % (menu[2:] + ']: ')
                r = self.client(program).run("fixture", approval_callback=approve)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(len(seen), 1)
                self.assertIn('CHOICE='+choice, r.stdout)
                self.assertTrue(seen[0].allow_session)
                self.assertEqual(seen[0].allow_permanent, choice == "a")

    def test_sigint_handler_output_drained_but_not_engine_ack(self):
        c = self.client('''import os,signal,sys,time
def interrupted(signum,frame):
 for _ in range(256):
  os.write(1,b'x'*8192); os.write(2,b'y'*8192)
 print('MOCK_INTERRUPT_REQUEST_ACK',flush=True)
 sys.exit(130)
signal.signal(signal.SIGINT,interrupted)
print('READY',flush=True)
time.sleep(60)
''', hard_timeout=.15, interrupt_grace=1, output_limit=32768)
        r = c.run("fixture")
        self.assertEqual(r.returncode, 130)
        self.assertTrue(r.timed_out)
        self.assertTrue(r.metadata['sigint_sent'])
        self.assertIn('MOCK_INTERRUPT_REQUEST_ACK', r.stdout)
        self.assertEqual(r.metadata['stderr_bytes'], 2*1024*1024)
        self.assertTrue(r.needs_review)
        self.assertFalse(r.cancelled)
        self.assertFalse(r.cancellation_confirmed)
        self.assertFalse(r.metadata['gateway_work_cancelled'])
        self.assert_clean()

    def test_graceful_leader_exit_still_kills_children_without_pipes(self):
        pidfile = self.root / 'closed-pipes-child.pid'
        program = '''import subprocess,sys,time,signal,pathlib
signal.signal(signal.SIGINT,lambda signum,frame: sys.exit(130))
p=subprocess.Popen([sys.executable,'-c','import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL)
pathlib.Path(%r).write_text(str(p.pid))
time.sleep(60)
''' % str(pidfile)
        r = self.client(program, hard_timeout=.2).run('fixture')
        self.assertEqual(r.returncode, 130)
        self.assertTrue(r.needs_review)
        self.assertFalse(r.cancelled)
        stat = Path('/proc') / pidfile.read_text() / 'stat'
        until = time.monotonic() + 1
        state = None
        while time.monotonic() < until:
            try:
                state = stat.read_text().split()[2]
            except (FileNotFoundError, ProcessLookupError):
                state = None
                break
            if state == 'Z':
                break
            time.sleep(.01)
        self.assertIn(state, (None, 'Z'))
        self.assert_clean()

    def test_detach_and_stream_result_130_are_not_cancellation_proof(self):
        for exit_code in (3, 130):
            with self.subTest(exit_code=exit_code):
                r = self.client("import sys; print('{\"type\":\"result\",\"exit_code\":130,\"session_id\":\"fixture\"}'); print('Detached; accepted work continues at the gateway.',file=sys.stderr); sys.exit(%d)" % exit_code).run("fixture")
                self.assertTrue(r.needs_review)
                self.assertFalse(r.cancelled)
                self.assertFalse(r.cancellation_confirmed)
                self.assertFalse(r.metadata['gateway_work_cancelled'])
                self.assertIn('native_settlement_unconfirmed', r.diagnostic)


if __name__ == '__main__':
    unittest.main()
