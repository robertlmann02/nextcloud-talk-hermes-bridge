"""Regression tests for long-request completion and the configured hard ceiling."""
import importlib
import json
import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock


class FakeProcess:
    pid = 123456789

    def __init__(self, *, slow=False, polls=(), returncode=0):
        self.slow = slow
        self.calls = 0
        self.returncode = returncode
        self.polls = iter(polls)

    def communicate(self, timeout=None):
        self.calls += 1
        if self.slow and self.calls == 1:
            raise subprocess.TimeoutExpired("controlled-test-process", float(timeout or 0))
        return "BACKGROUND_RESULT_MARKER", ""

    def poll(self):
        return next(self.polls, self.returncode)


class LongRequestTests(unittest.TestCase):
    def setUp(self):
        self.bridge = importlib.import_module("nextcloud_talk_hermes_bridge.bridge")

        settings = {
            "APPROVAL_PROMPTS": False,
            "SOFT_TIMEOUT": 180,
            "HARD_TIMEOUT": 24 * 60 * 60,
            "HEARTBEAT_INTERVAL": 180,
            "HERMES_HOME_DIR": "/nonexistent-test-home",
        }
        for name, value in settings.items():
            patcher = mock.patch.object(self.bridge, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in ["log", "post", "build_nextcloud_ai_context"]:
            patcher = mock.patch.object(self.bridge, name, return_value="")
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_process(self, proc, clock=None):
        with mock.patch.object(self.bridge.subprocess, "Popen", return_value=proc), \
             mock.patch.object(self.bridge.time, "sleep"), \
             mock.patch.object(self.bridge.os, "killpg") as kill:
            if clock is None:
                reply = self.bridge.ask("controlled test", "Test user")
            else:
                with mock.patch.object(self.bridge.time, "time", side_effect=clock):
                    reply = self.bridge.ask("controlled test", "Test user")
        return reply, kill

    def test_fast_completion_returns_output(self):
        reply, kill = self.run_process(FakeProcess())
        self.assertEqual(reply, "BACKGROUND_RESULT_MARKER")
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
        proc = FakeProcess(slow=True)
        reply, kill = self.run_process(proc)
        self.assertIn("Finished the Nextcloud Talk background run", reply)
        self.assertIn("BACKGROUND_RESULT_MARKER", reply)
        self.assertEqual(proc.calls, 2)
        kill.assert_not_called()

    def test_work_still_running_after_two_hours_is_not_killed(self):
        proc = FakeProcess(slow=True, polls=[None, None, 0, 0])
        reply, kill = self.run_process(proc, [0] + [7200] * 10)
        self.assertIn("BACKGROUND_RESULT_MARKER", reply)
        kill.assert_not_called()

    def test_overrun_past_twenty_four_hours_is_terminated(self):
        proc = FakeProcess(slow=True, polls=[None, None, 0])
        reply, kill = self.run_process(proc, [0, 90000, 90000])
        kill.assert_called_once_with(proc.pid, signal.SIGTERM)
        self.assertIn(str(24 * 60) + "-minute hard limit", reply)
        self.assertNotIn("BACKGROUND_RESULT_MARKER", reply)

    def test_nonzero_exit_is_not_reported_as_success(self):
        reply, _ = self.run_process(FakeProcess(slow=True, returncode=1))
        self.assertIn("internal Hermes bridge error", reply)
        self.assertNotIn("BACKGROUND_RESULT_MARKER", reply)


if __name__ == "__main__":
    unittest.main()
