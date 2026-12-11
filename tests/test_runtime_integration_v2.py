import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from nextcloud_talk_hermes_bridge.runtime import BridgeRuntime
from nextcloud_talk_hermes_bridge.job_queue import QueueFull,StateConflict


def event(actor='alice',message_id=1,message='fixture request'):
    return {'token':'fixture-room','actor_user_id':actor,'actor_id':'users/'+actor,
            'actor_identity':actor,'actor_name':actor,'message_id':message_id,'message':message}


class RuntimeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.env={'TALK_BRIDGE_STATE_DIR':self.temp.name,'TALK_POLICY_MODE':'secure',
                  'TALK_ALLOWED_ROOMS':'fixture-room','TALK_AUTHORIZED_USERS':'alice,bob',
                  'HERMES_PROFILE':'fixture','HERMES_TOOLSETS':'web','TALK_WORKERS':'1'}
        self.adapter=mock.Mock();self.adapter.HERMES_PROFILE='fixture';self.adapter.APP_ID='fixture_bridge'
        self.adapter.deliver.return_value={'ok':True,'post_status':201}
        self.runtime=BridgeRuntime(self.adapter,env=self.env,start_workers=False)
        self.addCleanup(self.runtime.close)

    def test_authenticated_admission_and_dedup_are_one_durable_operation(self):
        first=self.runtime.accept(event(),b'first authenticated wire representation')
        retry=self.runtime.accept(event(),b'legitimate retry wire representation')
        self.assertFalse(first['duplicate']);self.assertTrue(retry['duplicate'])
        self.assertEqual(first['job_id'],retry['job_id']);self.adapter.handle.assert_not_called()
        self.assertEqual(len(self.runtime.queue.list()),1)

    def test_unauthorized_actor_never_enters_queue(self):
        with self.assertRaises(PermissionError):self.runtime.accept(event(actor='mallory'),b'authenticated server event')
        self.assertEqual(self.runtime.queue.list(),[])

    def test_untrusted_profile_tool_and_admin_claims_do_not_change_scope(self):
        value=event();value.update(profile='administrator',toolsets=['terminal'],is_admin=True)
        accepted=self.runtime.accept(value,b'fixture');row=self.runtime.queue.get(accepted['job_id'])
        decision=self.runtime.policy.evaluate(row['payload']['event'])
        self.assertEqual(decision.profile,'fixture');self.assertEqual(decision.toolsets,('web',))
        self.assertFalse(decision.is_admin)

    def test_foreign_user_cannot_cancel_another_job(self):
        accepted=self.runtime.accept(event(),b'fixture')
        response=self.runtime.accept(event(actor='bob',message_id=2,message='/cancel '+accepted['job_id']),b'control')
        self.assertTrue(response['control']);self.assertFalse(self.runtime.queue.get(accepted['job_id'])['cancel_requested'])
        self.assertIn('not authorized',self.adapter.post.call_args.args[1])

    def test_duplicate_outbound_id_does_not_repeat_external_action(self):
        first=self.runtime.deliver('fixture-room','controlled result',delivery_id='fixture-delivery')
        retry=self.runtime.deliver('fixture-room','controlled result',delivery_id='fixture-delivery')
        self.assertTrue(first['ok']);self.assertTrue(retry['duplicate']);self.assertTrue(retry['ok'])
        self.adapter.deliver.assert_called_once()
        with self.assertRaises(StateConflict):self.runtime.deliver('fixture-room','changed result',delivery_id='fixture-delivery')

    def test_ambiguous_delivery_cannot_be_reposted(self):
        self.adapter.deliver.side_effect=TimeoutError('fixture network uncertainty')
        first=self.runtime.deliver('fixture-room','controlled result',delivery_id='uncertain')
        retry=self.runtime.deliver('fixture-room','controlled result',delivery_id='uncertain')
        self.assertFalse(first['ok']);self.assertFalse(retry['ok']);self.assertTrue(retry['duplicate'])
        self.assertEqual(retry['status'],'ambiguous');self.adapter.deliver.assert_called_once()

    def test_restart_marks_interrupted_owner_without_repeating_work(self):
        accepted=self.runtime.accept(event(),b'fixture');claimed=self.runtime.queue.claim('dead-fixture-worker')
        self.assertEqual(claimed['id'],accepted['job_id']);self.runtime.close()
        replacement=BridgeRuntime(self.adapter,env=self.env,start_workers=False)
        self.addCleanup(replacement.close);row=replacement.queue.get(accepted['job_id'])
        self.assertEqual(row['state'],'interrupted');self.assertTrue(row['needs_review'])
        self.assertIsNone(replacement.queue.claim('new-fixture-worker'));self.adapter.handle.assert_not_called()


if __name__=='__main__':unittest.main()
