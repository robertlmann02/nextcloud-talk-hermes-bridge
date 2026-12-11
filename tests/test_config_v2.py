import unittest
from nextcloud_talk_hermes_bridge.config import BridgeSettings,ConfigurationError

class SettingsTests(unittest.TestCase):
    def test_fresh_defaults_are_bounded_and_do_not_bypass_approval(self):
        config=BridgeSettings.from_env({})
        self.assertFalse(config.yolo);self.assertFalse(config.accept_hooks)
        self.assertTrue(config.approval_prompts);self.assertFalse(config.log_conversations)
        self.assertEqual(config.workers,2);self.assertEqual(config.max_concurrent_jobs,2)
        self.assertEqual(config.toolsets,'web,vision');self.assertEqual(config.session_source,'tool')
    def test_explicit_existing_preferences_survive(self):
        config=BridgeSettings.from_env({'HERMES_YOLO':'1','HERMES_ACCEPT_HOOKS':'true','TALK_APPROVAL_PROMPTS':'0','HERMES_TOOLSETS':'terminal,file,memory','TALK_BRIDGE_HARD_TIMEOUT':'86400'})
        self.assertTrue(config.yolo);self.assertTrue(config.accept_hooks)
        self.assertFalse(config.approval_prompts);self.assertEqual(config.toolsets,'terminal,file,memory')
        self.assertEqual(config.hard_timeout,86400)
    def test_explicit_empty_tools_is_not_replaced_by_defaults(self):
        self.assertEqual(BridgeSettings.from_env({'HERMES_TOOLSETS':''}).toolsets,'')
    def test_invalid_values_do_not_echo_supplied_sensitive_text(self):
        sentinel='unit-test-credential-sentinel'
        for name in ['TALK_WORKERS','HERMES_YOLO','HERMES_SESSION_SOURCE']:
            with self.subTest(name=name):
                with self.assertRaises(ConfigurationError) as error:BridgeSettings.from_env({name:sentinel})
                self.assertNotIn(sentinel,str(error.exception));self.assertIn(name,str(error.exception))
    def test_concurrency_cannot_exceed_worker_budget(self):
        with self.assertRaises(ConfigurationError):BridgeSettings.from_env({'TALK_WORKERS':'2','TALK_MAX_CONCURRENT_JOBS':'3'})
    def test_unbounded_request_or_output_is_rejected(self):
        for name in ['TALK_MAX_REQUEST_BYTES','TALK_OUTPUT_MAX_CHARS','TALK_HTTP_MAX_CONNECTIONS']:
            with self.subTest(name=name),self.assertRaises(ConfigurationError):BridgeSettings.from_env({name:'999999999999'})
    def test_descriptive_legacy_source_is_identity_not_native_enum(self):
        config=BridgeSettings.from_env({'HERMES_SOURCE':'custom-adapter-identity'})
        self.assertEqual(config.bridge_identity,'custom-adapter-identity');self.assertEqual(config.session_source,'tool')
    def test_diagnostics_do_not_retain_or_expose_secrets(self):
        config=BridgeSettings.from_env({'APP_SECRET':'unit-test-secret','TALK_BOT_SECRET':'unit-test-bot-secret','TALK_BRIDGE_STATE_DIR':'/private/fixture-state'})
        summary=str(config.public_summary());self.assertNotIn('secret',summary);self.assertNotIn('/private',summary)
        self.assertNotIn('unit-test-secret',repr(config))

if __name__=='__main__':unittest.main()
