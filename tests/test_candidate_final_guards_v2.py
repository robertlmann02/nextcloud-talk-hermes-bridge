"""Parent integration guards; no providers, production routes or real profiles."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nextcloud_talk_hermes_bridge.logging_config import configure_logging
from nextcloud_talk_hermes_bridge.runtime import ExecutionUncertain
from nextcloud_talk_hermes_bridge.permissions import PermissionPolicy


class CandidateFinalGuards(unittest.TestCase):
    def test_shared_native_profile_requires_operator_trust(self):
        policy = PermissionPolicy.from_env({'TALK_ALLOWED_ROOMS': 'room', 'TALK_AUTHORIZED_USERS': 'alice,bob'})
        decision = policy.evaluate({'token': 'room', 'actor_user_id': 'alice'})
        with self.assertRaisesRegex(PermissionError, 'shared_native_profile'):
            policy.assert_native_profile_boundary(decision)

    def test_distinct_native_profiles_preserve_existing_memory(self):
        policy = PermissionPolicy.from_env({'TALK_ALLOWED_ROOMS': 'room', 'TALK_AUTHORIZED_USERS': 'alice,bob',
            'TALK_POLICY_USERS': '{"alice":{"profile":"alice-private"},"bob":{"profile":"bob-private"}}'})
        policy.assert_native_profile_boundary(policy.evaluate({'token': 'room', 'actor_user_id': 'alice'}))

    def test_explicit_trusted_native_profile_sharing_is_preserved(self):
        policy = PermissionPolicy.from_env({'TALK_ALLOWED_ROOMS': 'room', 'TALK_AUTHORIZED_USERS': 'alice,bob',
                                           'TALK_ALLOW_SHARED_NATIVE_PROFILE': '1'})
        policy.assert_native_profile_boundary(policy.evaluate({'token': 'room', 'actor_user_id': 'alice'}))

    def test_unconfirmed_success_result_is_not_a_successful_answer(self):
        from nextcloud_talk_hermes_bridge import bridge
        with tempfile.TemporaryDirectory() as root:
            execution = SimpleNamespace(
                decision=SimpleNamespace(profile='fixture', toolsets=('web',)),
                runtime=Mock(), cancellation=threading.Event())
            client = Mock()
            client.run.return_value = SimpleNamespace(needs_review=True, returncode=0,
                cancelled=False, timed_out=False, stdout='must not be returned')
            settings = SimpleNamespace(state_dir=Path(root), output_max_chars=65536)
            with patch.object(bridge, 'current_execution', return_value=execution), \
                 patch.object(bridge, 'build_nextcloud_ai_context', return_value=''), \
                 patch.object(bridge.BridgeSettings, 'from_env', return_value=settings), \
                 patch.object(bridge.HermesClient, 'from_env', return_value=client):
                with self.assertRaisesRegex(ExecutionUncertain, 'settlement_unconfirmed'):
                    bridge.ask('controlled fixture', 'fixture actor')

    def test_explicit_log_file_does_not_chmod_shared_parent(self):
        with tempfile.TemporaryDirectory() as root:
            parent = Path(root) / 'existing-parent'
            parent.mkdir(mode=0o750)
            before = parent.stat().st_mode
            logger = configure_logging(parent, logger_name='fixture.explicit.log', filename='legacy.log',
                                       manage_directory_permissions=False)
            try:
                logger.info('never persist this fixture content')
                self.assertEqual(parent.stat().st_mode, before)
                self.assertEqual((parent / 'legacy.log').stat().st_mode & 0o777, 0o600)
                self.assertNotIn('never persist', (parent / 'legacy.log').read_text())
            finally:
                for handler in list(logger.handlers):
                    logger.removeHandler(handler)
                    handler.close()

    def test_log_filename_cannot_escape_parent(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                configure_logging(root, filename='../outside')


if __name__ == '__main__':
    unittest.main()
