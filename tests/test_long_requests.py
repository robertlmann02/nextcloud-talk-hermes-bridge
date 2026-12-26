"""Offline benign-child regressions, not live Hermes/gateway execution proof.

Budget tests accelerate only the client's monotonic clock, while executing the
actual selector/pipes/process-group timeout branches against real Python children.
"""
import importlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


class LongRequestTests(unittest.TestCase):
    def setUp(self):
        self.bridge = importlib.import_module("nextcloud_talk_hermes_bridge.bridge")
        self.transport = importlib.import_module("nextcloud_talk_hermes_bridge.hermes_client")
        self.tmp = tempfile.TemporaryDirectory(prefix="long-request-", dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.scratch_dir = self.root / "queries"
        settings = {
            "APPROVAL_PROMPTS": False,
            "SOFT_TIMEOUT": 180,
            "HARD_TIMEOUT": 24 * 60 * 60,
            "HEARTBEAT_INTERVAL": 180,
            "HERMES_HOME_DIR": str(self.root),
        }
        for name, value in settings.items():
            patcher = mock.patch.object(self.bridge, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in ["log", "post", "build_nextcloud_ai_context"]:
            patcher = mock.patch.object(self.bridge, name, return_value="")
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_process(self, *, delay: float = 0, returncode: int = 0, scale: float = 1):
        original_factory = self.bridge.HermesClient.from_env
        original_run = self.bridge.HermesClient.run
        original_killpg = os.killpg
        original_mkstemp = self.transport.tempfile.mkstemp
        query_paths = []
        results = []
        def factory(env, **kwargs):
            program = (f"import time,sys; time.sleep({delay!r}); "
                       f"import json; print(json.dumps(dict(type='result', exit_code=0, text='BACKGROUND_RESULT_MARKER'))); sys.exit({returncode!r})")
            kwargs.update(executable=[sys.executable, "-c", program], cwd=self.root,
                          scratch_dir=self.scratch_dir,
                          interrupt_grace=.1, terminate_grace=.1)
            return original_factory(env, **kwargs)
        def mkstemp(*args, **kwargs):
            fd, path = original_mkstemp(*args, **kwargs)
            query_paths.append(Path(path))
            return fd, path
        def run(client, prompt, **kwargs):
            self.assertEqual(client.hard_timeout, 86400)
            self.assertEqual(client.scratch_dir, self.scratch_dir)
            progress = kwargs['progress_callback']
            with mock.patch.object(self.bridge, 'post') as send:
                progress('tool', 200)
                send.assert_not_called()
                progress('background', 180)
                progress('heartbeat', 360)
                self.assertEqual(send.call_args_list, [
                    mock.call('fixture-room', f'Still working on your request. {m} minutes elapsed.', 0)
                    for m in (3, 6)])
            result = original_run(client, prompt, **kwargs)
            self.assertEqual(len(query_paths), 1)
            self.assertEqual(query_paths[0].parent, self.scratch_dir)
            self.assertFalse(query_paths[0].exists())
            self.assertFalse(list(client.scratch_dir.glob("hermes-query-*")))
            results.append(result)
            return result
        real_monotonic = time.monotonic
        start = real_monotonic()
        clock = SimpleNamespace(monotonic=lambda: start + (real_monotonic() - start) * scale,
                                sleep=time.sleep)
        with mock.patch.object(self.bridge.HermesClient, "from_env", side_effect=factory), \
             mock.patch.object(self.bridge.HermesClient, "run", run), \
             mock.patch.object(self.transport.tempfile, "mkstemp", side_effect=mkstemp), \
             mock.patch.object(self.transport, "time", clock), \
             mock.patch.object(self.transport.os, "killpg", wraps=original_killpg) as kill:
            reply = self.bridge.ask("controlled test", "Test user", token="fixture-room")
        self.assertEqual(len(results), 1)
        self.assertFalse(list(self.scratch_dir.glob("hermes-query-*")))
        return reply, kill, results[0]

    def test_fast_completion_returns_output(self):
        reply, kill, result = self.run_process()
        self.assertEqual(reply, "BACKGROUND_RESULT_MARKER")
        self.assertEqual(result.returncode, 0)
        kill.assert_not_called()

    def test_default_timeout_policy_matches_long_request_example(self):
        env = dict(os.environ)
        for key in ["TALK_BRIDGE_SOFT_TIMEOUT", "TALK_BRIDGE_HARD_TIMEOUT", "TALK_BRIDGE_BACKGROUND_HEARTBEAT"]:
            env.pop(key, None)
        code = (
            "import json; from nextcloud_talk_hermes_bridge import bridge as b; "
            "print(json.dumps([b.SOFT_TIMEOUT,b.HARD_TIMEOUT,b.HEARTBEAT_INTERVAL]))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
            env=env, text=True, capture_output=True, check=True,
        )
        self.assertEqual(json.loads(result.stdout), [180, 24 * 60 * 60, 180])

    def test_background_completion_drains_output_after_wait(self):
        reply, kill, result = self.run_process(delay=.15, scale=10000)
        self.assertEqual(reply, "BACKGROUND_RESULT_MARKER")
        self.assertIn("BACKGROUND_RESULT_MARKER", reply)
        self.assertTrue(result.background_notice_sent)
        self.assertGreater(result.metadata["stdout_bytes"], 0)
        self.assertFalse(result.timed_out)
        kill.assert_not_called()

    def test_work_still_running_after_two_hours_is_not_killed(self):
        reply, kill, result = self.run_process(delay=.2, scale=40000)
        self.assertGreaterEqual(result.elapsed, 7200)
        self.assertLess(result.elapsed, 86400)
        self.assertFalse(result.timed_out)
        self.assertIn("BACKGROUND_RESULT_MARKER", reply)
        kill.assert_not_called()

    def test_overrun_past_twenty_four_hours_is_terminated(self):
        reply, kill, result = self.run_process(delay=5, scale=900000)
        self.assertTrue(result.timed_out)
        self.assertGreaterEqual(result.elapsed, 86400)
        self.assertTrue(result.metadata["local_process_stopped"])
        self.assertIsNotNone(result.pid)
        self.assertTrue(any(call.args[0] == result.pid for call in kill.call_args_list))
        with self.assertRaises(ProcessLookupError):
            os.kill(result.pid, 0)
        self.assertIn("configured hard limit", reply)
        self.assertNotIn("BACKGROUND_RESULT_MARKER", reply)

    def test_nonzero_exit_is_not_reported_as_success(self):
        reply, _, result = self.run_process(delay=.15, returncode=1, scale=10000)
        self.assertEqual(result.returncode, 1)
        self.assertTrue(result.background_notice_sent)
        self.assertIn("internal Hermes bridge error", reply)
        self.assertNotIn("BACKGROUND_RESULT_MARKER", reply)


if __name__ == "__main__":
    unittest.main()
