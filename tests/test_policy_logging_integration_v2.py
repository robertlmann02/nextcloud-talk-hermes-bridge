import json
from pathlib import Path
import stat
import tempfile
import unittest
from nextcloud_talk_hermes_bridge.permissions import PermissionPolicy
from nextcloud_talk_hermes_bridge.approvals import ApprovalManager
from nextcloud_talk_hermes_bridge.logging_config import configure_private_content_logging


class UserPolicyIntegrationTests(unittest.TestCase):
    def policy(self, **values):
        env={'TALK_ALLOWED_ROOMS':'fixture-room','TALK_AUTHORIZED_USERS':'alice,bob',
             'HERMES_PROFILE':'fixture','HERMES_TOOLSETS':'web,vision,terminal'}
        env.update(values)
        return PermissionPolicy.from_env(env)

    def event(self, actor='alice'):
        return {'token':'fixture-room','actor_user_id':actor}

    def test_user_tools_intersect_global_and_room_grants(self):
        policy=self.policy(TALK_POLICY_ROUTES=json.dumps({'fixture-room':{'tools':['web','vision']}}),
                           TALK_POLICY_USERS=json.dumps({'alice':{'tools':['web','terminal']}}))
        self.assertEqual(policy.evaluate(self.event()).toolsets,('web',))
        self.assertEqual(policy.evaluate(self.event('bob')).toolsets,('vision','web'))

    def test_user_profile_is_operator_owned_not_message_claim(self):
        policy=self.policy(TALK_POLICY_USERS=json.dumps({'alice':{'profile':'isolated-fixture'}}))
        event=self.event();event['profile']='forged-profile'
        self.assertEqual(policy.evaluate(event).profile,'isolated-fixture')

    def test_conflicting_explicit_profile_routes_fail_closed(self):
        policy=self.policy(TALK_POLICY_ROUTES=json.dumps({'fixture-room':{'profile':'room-fixture'}}),
                           TALK_POLICY_USERS=json.dumps({'alice':{'profile':'user-fixture'}}))
        decision=policy.evaluate(self.event());self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason,'profile_route_conflict')

    def test_user_deny_wins_over_administrator(self):
        policy=self.policy(TALK_ADMIN_USERS='alice',TALK_POLICY_USERS=json.dumps({'alice':{'deny':True}}))
        self.assertFalse(policy.evaluate(self.event()).allowed)

    def test_unknown_operator_policy_fields_are_rejected(self):
        with self.assertRaises(ValueError):self.policy(TALK_POLICY_USERS=json.dumps({'alice':{'is_admin':True}}))


class ApprovalCompatibilityTests(unittest.TestCase):
    def test_session_reaction_requires_both_operator_and_native_permission(self):
        manager=ApprovalManager();pending=manager.create('room','alice','run','action','benign fixture action',
                                  allowed_decisions=('once','session'),native_advertised_decisions=('once','session'))
        manager.bind_prompt(pending.request_id,'100')
        self.assertTrue(manager.resolve_reaction('room','alice','100','🔁'))
        self.assertEqual(manager.wait(pending),'session')
        restricted=manager.create('room','alice','run2','action','benign fixture action')
        manager.bind_prompt(restricted.request_id,'101')
        self.assertFalse(manager.resolve_reaction('room','alice','101','🔁'))
        manager.cancel_run('run2')

    def test_stop_reaction_denies_without_granting_permissions(self):
        manager=ApprovalManager();pending=manager.create('room','alice','run','action','benign fixture action')
        manager.bind_prompt(pending.request_id,'100')
        self.assertTrue(manager.resolve_reaction('room','alice','100','🛑'))
        self.assertIsNone(manager.wait(pending))


class PrivateLoggingTests(unittest.TestCase):
    def close(self,logger):
        for handler in list(logger.handlers):logger.removeHandler(handler);handler.close()

    def test_disabled_content_logging_does_not_touch_filesystem(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'not-created'
            self.assertIsNone(configure_private_content_logging(path));self.assertFalse(path.exists())

    def test_explicit_content_logging_redacts_and_is_private(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'private';secret='fixture-'+('x'*32)
            logger=configure_private_content_logging(path,enabled=True,known_secrets=(secret,))
            assert logger is not None
            try:logger.info('fixture conversation password='+secret+'\nnext line')
            finally:self.close(logger)
            text=(path/'private-content.jsonl').read_text();self.assertNotIn(secret,text)
            self.assertIn('fixture conversation',json.loads(text)['message']);self.assertEqual(len(text.splitlines()),1)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o700)
            self.assertEqual(stat.S_IMODE((path/'private-content.jsonl').stat().st_mode),0o600)

    def test_private_logs_rotate_with_restrictive_permissions(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/'private';logger=configure_private_content_logging(path,enabled=True,max_bytes=128,backups=2)
            assert logger is not None
            try:
                for _ in range(8):logger.info('controlled fixture line '+('x'*60))
            finally:self.close(logger)
            files=list(path.iterdir());self.assertLessEqual(len(files),3);self.assertGreater(len(files),1)
            self.assertTrue(all(stat.S_IMODE(p.stat().st_mode)==0o600 for p in files))


if __name__=='__main__':unittest.main()
