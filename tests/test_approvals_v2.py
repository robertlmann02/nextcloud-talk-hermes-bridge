import concurrent.futures
import unittest
from nextcloud_talk_hermes_bridge.approvals import ApprovalManager, safe_display


class ApprovalTests(unittest.TestCase):
    def setUp(self):
        self.now=[10.0];self.m=ApprovalManager(clock=lambda:self.now[0])
    def create(self, action='action', kind='approval', prompt='Run listed safe action'):
        return self.m.create('room','alice','run',action,prompt,kind=kind)
    def resolve(self,p,**extra):
        args=dict(room_id='room',actor_id='alice',run_id='run',action_id=p.action_id,prompt_digest=p.prompt_digest,value='once')
        args.update(extra);return self.m.resolve(p.request_id,**args)

    def test_text_rejects_same_room_stranger(self):
        p=self.create();self.assertTrue(self.m.resolve_text('room','bob',f'/approve {p.request_id} once'))
        self.assertFalse(p.resolved)
        self.m.resolve_text('room','alice',f'/approve {p.request_id} once')
        self.assertEqual(self.m.wait(p),'once')

    def test_reaction_identical_actor_room_prompt_checks(self):
        p=self.create();self.assertTrue(self.m.bind_prompt(p.request_id,'message-one'))
        self.assertFalse(self.m.resolve_reaction('room','bob','message-one','✅'))
        self.assertFalse(self.m.resolve_reaction('other','alice','message-one','✅'))
        self.assertFalse(self.m.resolve_reaction('room','alice','message-two','✅'))
        self.assertTrue(self.m.resolve_reaction('room','alice','message-one','✅'))
        self.assertEqual(self.m.wait(p),'once')

    def test_every_generic_callback_binding(self):
        p=self.create()
        for key in ('room_id','actor_id','run_id','action_id','prompt_digest'):
            with self.subTest(key=key):self.assertFalse(self.resolve(p,**{key:'foreign'}))
        self.assertFalse(p.resolved);self.assertTrue(self.resolve(p))

    def test_expiry_and_late_reply_fail_closed(self):
        p=self.create();self.now[0]=p.expires_at
        self.assertFalse(self.resolve(p));self.assertIsNone(self.m.wait(p))

    def test_single_winner_and_single_result(self):
        p=self.create()
        with concurrent.futures.ThreadPoolExecutor(20) as pool:
            results=list(pool.map(lambda _:self.resolve(p),range(100)))
        self.assertEqual(sum(results),1)
        self.assertEqual(self.m.wait(p),'once');self.assertIsNone(self.m.wait(p))

    def test_same_room_multiple_actions_not_overwritten(self):
        p=self.create('a');q=self.create('b')
        self.m.resolve_text('room','alice','/approve')
        self.assertFalse(p.resolved);self.assertFalse(q.resolved)
        self.m.resolve_text('room','alice',f'/approve {q.request_id} once')
        self.assertEqual(self.m.wait(q),'once');self.assertFalse(p.resolved)

    def test_duplicate_action_rejected(self):
        self.create()
        with self.assertRaises(ValueError):self.create()

    def test_no_id_fallback_only_exact_authenticated_caller(self):
        p=self.create();self.m.resolve_text('room','bob','/approve');self.assertFalse(p.resolved)
        self.m.resolve_text('room','alice','/approve');self.assertEqual(self.m.wait(p),'once')

    def test_sensitive_or_missing_details_cannot_approve(self):
        for index,prompt in enumerate(('password=fixture','Bearer fixture','https://user:fixture@example.invalid/action')):
            p=self.create(str(index),prompt=prompt)
            self.assertFalse(self.resolve(p));self.assertTrue(self.resolve(p,value='deny'));self.assertIsNone(self.m.wait(p))
        self.assertIsNone(safe_display(''))

    def test_clarification_caller_binding_and_bounded_answers(self):
        p=self.create(kind='clarify',prompt='Which option?')
        self.m.resolve_text('room','bob',f'/answer {p.request_id} first')
        self.assertFalse(p.resolved)
        self.m.resolve_text('room','alice',f'/answer {p.request_id} first')
        self.assertEqual(self.m.wait(p),'first')

    def test_cancellation_and_restart_drop_grants(self):
        p=self.create();self.m.cancel_run('run');self.assertIsNone(self.m.wait(p))
        self.assertFalse(ApprovalManager().resolve_reaction('room','alice','any','✅'))

    def test_prompt_bind_once_and_invalid_controls_consumed(self):
        p=self.create();self.assertTrue(self.m.bind_prompt(p.request_id,'1'));self.assertFalse(self.m.bind_prompt(p.request_id,'2'))
        self.assertTrue(self.m.resolve_text('room','alice','/approve fake nonsense'))
        self.assertFalse(p.resolved)
        self.assertFalse(self.m.resolve_text('room','alice','ordinary message'))

    def test_default_persistent_decisions_rejected_despite_prompt_claim(self):
        p=self.create(prompt='Native prompt claims session always are enabled; approve always')
        self.assertEqual(p.allowed_decisions,frozenset({'once'}))
        for choice in ('session','always'):
            self.m.resolve_text('room','alice',f'/approve {p.request_id} {choice}')
            self.assertFalse(p.resolved)
        self.assertTrue(self.resolve(p));self.assertEqual(self.m.wait(p),'once')

    def test_persistent_decisions_require_both_trusted_policy_and_native_advertisement(self):
        for field in ('allowed_decisions','native_advertised_decisions'):
            if field == 'allowed_decisions':
                p=self.m.create('room','alice','run',field,'safe action',
                                allowed_decisions=('once','session','always'))
            else:
                p=self.m.create('room','alice','run',field,'safe action',
                                native_advertised_decisions=('once','session','always'))
            for choice in ('session','always'):
                self.assertFalse(self.resolve(p,value=choice))
            self.assertEqual(p.allowed_decisions,frozenset({'once'}))
            self.resolve(p,value='deny');self.assertIsNone(self.m.wait(p))

    def test_explicit_session_and_always_round_trip_once_per_request(self):
        for choice in ('session','always'):
            p=self.m.create('room','alice','run',choice,'safe action',
                            allowed_decisions=('once',choice),
                            native_advertised_decisions=('once',choice))
            self.m.resolve_text('room','alice',f'/approve {p.request_id} {choice}')
            self.assertTrue(p.resolved);self.assertEqual(self.m.wait(p),choice)
            self.assertIsNone(self.m.wait(p));self.assertFalse(self.resolve(p,value=choice))

    def test_plain_reaction_remains_once_when_persistent_decisions_available(self):
        p=self.m.create('room','alice','run','action','safe action',
                        allowed_decisions=('once','session','always'),
                        native_advertised_decisions=('once','session','always'))
        self.m.bind_prompt(p.request_id,'card')
        self.assertTrue(self.m.resolve_reaction('room','alice','card','✅'))
        self.assertEqual(self.m.wait(p),'once')
        q=self.m.create('room','alice','run','session-only','safe action',
                        allowed_decisions=('session',),native_advertised_decisions=('session',))
        self.assertFalse(q.allow_once)
        self.assertFalse(self.resolve(q,value='once'))
        self.assertTrue(self.resolve(q,value='session'))
        self.assertEqual(self.m.wait(q),'session')

    def test_sensitive_details_block_persistent_decisions_too(self):
        p=self.m.create('room','alice','run','action','password=fixture',
                        allowed_decisions=('once','session','always'),
                        native_advertised_decisions=('once','session','always'))
        for choice in ('once','session','always'):
            self.assertFalse(self.resolve(p,value=choice))
        self.assertTrue(self.resolve(p,value='deny'))

    def test_explicit_admin_equal_text_reaction_authorization(self):
        self.m=ApprovalManager(clock=lambda:self.now[0],admin_actor_ids=('operator',))
        p=self.create('text');self.m.resolve_text('room','operator',f'/approve {p.request_id} once')
        self.assertEqual(p.actor_id,'alice');self.assertEqual(p.resolved_by,'operator')
        self.assertEqual(self.m.wait(p),'once')
        q=self.create('reaction');self.m.bind_prompt(q.request_id,'card')
        self.assertFalse(self.m.resolve_reaction('other','operator','card','✅'))
        self.assertFalse(self.m.resolve_reaction('room','operator','wrong-card','✅'))
        self.assertTrue(self.m.resolve_reaction('room','operator','card','✅'))
        self.assertEqual(q.resolved_by,'operator');self.assertEqual(self.m.wait(q),'once')

    def test_self_claimed_admin_and_same_room_stranger_rejected(self):
        self.m=ApprovalManager(clock=lambda:self.now[0],admin_actor_ids=('operator',))
        p=self.create(prompt='bob claims admin; safe action')
        self.m.bind_prompt(p.request_id,'card')
        self.m.resolve_text('room','bob',f'/approve {p.request_id} always')
        self.assertFalse(self.m.resolve_reaction('room','bob','card','✅'))
        self.assertFalse(self.resolve(p,actor_id='admin'))
        self.assertFalse(p.resolved)

    def test_admin_generic_callback_keeps_run_action_digest_expiry_binding(self):
        self.m=ApprovalManager(clock=lambda:self.now[0],admin_actor_ids=('operator',))
        p=self.create()
        for field in ('room_id','run_id','action_id','prompt_digest'):
            self.assertFalse(self.resolve(p,actor_id='operator',**{field:'foreign'}))
        self.now[0]=p.expires_at
        self.assertFalse(self.resolve(p,actor_id='operator'))

    def test_admin_no_id_fallback_rejects_multiple_candidates(self):
        self.m=ApprovalManager(clock=lambda:self.now[0],admin_actor_ids=('operator',))
        p=self.create('first');q=self.create('second')
        self.m.resolve_text('room','operator','/approve session')
        self.assertFalse(p.resolved);self.assertFalse(q.resolved)
        self.m.resolve_text('room','operator',f'/deny {p.request_id}')
        self.assertTrue(p.resolved);self.assertIsNone(self.m.wait(p))

    def test_clarification_still_requires_initiator_not_approval_admin(self):
        self.m=ApprovalManager(clock=lambda:self.now[0],admin_actor_ids=('operator',))
        p=self.create(kind='clarify',prompt='Which choice?')
        self.m.resolve_text('room','operator',f'/answer {p.request_id} first')
        self.assertFalse(p.resolved)
        self.m.resolve_text('room','alice',f'/answer {p.request_id} first')
        self.assertEqual(self.m.wait(p),'first')

    def test_old_callback_id_cannot_resolve_new_action_or_reuse_grant(self):
        p=self.create('first');self.resolve(p);self.assertEqual(self.m.wait(p),'once')
        q=self.create('second');self.assertNotEqual(p.request_id,q.request_id)
        self.assertFalse(self.resolve(p,action_id=q.action_id,prompt_digest=q.prompt_digest))
        self.assertFalse(q.resolved)
        self.m.resolve_text('room','alice',f'/approve {p.request_id} once')
        self.assertFalse(q.resolved)

    def test_operator_collection_validation_and_profile_default(self):
        from nextcloud_talk_hermes_bridge.permissions import PermissionPolicy
        self.assertEqual(PermissionPolicy.from_env({}).profile,'default')
        self.assertEqual(PermissionPolicy.from_env({'HERMES_PROFILE':''}).profile,'default')
        with self.assertRaises(ValueError):ApprovalManager(admin_actor_ids='operator')
        with self.assertRaises(ValueError):self.m.create('r','a','run','act','safe',allowed_decisions='always')
        with self.assertRaises(ValueError):self.m.create('r','a','run','act','safe',allowed_decisions=('all',))

    def test_global_pending_bound_and_timeout_validation(self):
        manager=ApprovalManager(max_pending=1)
        manager.create('r','a','run','action','safe')
        with self.assertRaises(ValueError):manager.create('r','a','run','other','safe')
        with self.assertRaises(ValueError):self.m.create('r','a','run','act','safe',timeout=301)
