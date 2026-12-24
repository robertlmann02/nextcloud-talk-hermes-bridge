"""Public packaging contracts; no gateway, credentials or live services required."""
from pathlib import Path
import re
import tomllib
import unittest
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]


class PackagingQualityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
        cls.info = ET.parse(ROOT / 'appinfo/info.xml').getroot()

    def test_versions_agree(self):
        version = self.project['project']['version']
        self.assertEqual(version, '1.1.2')
        self.assertEqual(self.info.findtext('version'), version)
        self.assertEqual(self.info.findtext('external-app/docker-install/image-tag'), version)
        self.assertIn(f'org.opencontainers.image.version="{version}"', (ROOT / 'Dockerfile').read_text())
        self.assertIn(f'version: {version}', (ROOT / 'hermes_plugins/nextcloud_talk/plugin.yaml').read_text())

    def test_license_and_branding_preserved(self):
        self.assertEqual(self.project['project']['license'], 'MIT')
        self.assertEqual(self.project['project']['license-files'], ['LICENSE'])
        self.assertEqual(self.info.findtext('licence'), 'MIT')
        self.assertIn('MIT License', (ROOT / 'LICENSE').read_text())
        self.assertIn('MannIndustries', (ROOT / 'SECURITY.md').read_text())
        self.assertEqual(self.info.findtext('author'), 'Robert Mann')

    def test_runtime_has_no_python_dependencies(self):
        self.assertEqual(self.project['project']['dependencies'], [])
        self.assertEqual(self.project['project']['requires-python'], '>=3.11')

    def test_packaged_plugin_and_migrations(self):
        data = self.project['tool']['setuptools']['package-data']
        self.assertIn('plugin.yaml', data['hermes_plugins.nextcloud_talk'])
        self.assertTrue((ROOT / 'nextcloud_talk_hermes_bridge/migrations/__init__.py').is_file())
        self.assertTrue((ROOT / 'hermes_plugins/nextcloud_talk/plugin.yaml').is_file())

    def test_team_configuration_example_is_shipped(self):
        import json
        from nextcloud_talk_hermes_bridge.team_config import TeamConfig
        example = ROOT / 'docs/examples/team-mode.json'
        data = json.loads(example.read_text())
        config = TeamConfig.from_env({'TALK_TEAM_MODE': '1', 'TALK_TEAM_CONFIG': example.read_text(),
                                      'NEXTCLOUD_URL': data['site'], 'HERMES_PROFILE': data['profile']})
        self.assertEqual(len(config.roles), 16)
        self.assertIn('*.json', (ROOT / 'MANIFEST.in').read_text().split('recursive-include docs ', 1)[1].splitlines()[0])
        self.assertIn('TALK_TEAM_MODE=0', (ROOT / '.env.example').read_text())

    def test_public_entrypoints_preserved(self):
        scripts = self.project['project']['scripts']
        self.assertEqual(scripts['nextcloud-talk-hermes-bridge'], 'nextcloud_talk_hermes_bridge.bridge:main')
        self.assertEqual(scripts['nextcloud-talk-hermes-cron-install'],
                         'nextcloud_talk_hermes_bridge.hermes_cron_install:main')

    def test_example_defaults_are_least_privilege(self):
        text = (ROOT / '.env.example').read_text()
        values = dict(re.findall(r'^([A-Z_]+)=(.*)$', text, re.MULTILINE))
        for key, value in {'HERMES_TOOLSETS': 'web,vision', 'HERMES_YOLO': '0',
                           'HERMES_ACCEPT_HOOKS': '0', 'TALK_LOG_CONVERSATIONS': '0',
                           'TALK_POLICY_MODE': 'secure', 'TALK_AUTHORIZED_USERS': '',
                           'TALK_ALLOWED_ROOMS': ''}.items():
            self.assertEqual(values[key], value, key)
        self.assertEqual(values['TALK_POLICY_USERS'], "'{}'")
        self.assertEqual(values['TALK_POLICY_ROUTES'], "'{}'")

    def test_container_is_nonroot_and_backend_explicit(self):
        docker = (ROOT / 'Dockerfile').read_text()
        self.assertIn('USER bridge', docker)
        self.assertIn('COPY hermes_plugins', docker)
        self.assertIn('HERMES_REQUIREMENT', docker)
        self.assertNotIn('pip install hermes-agent', docker)
        self.assertIn('HEALTHCHECK', docker)

    def test_workflows_do_not_publish(self):
        docker = (ROOT / '.github/workflows/docker.yml').read_text()
        self.assertIn('push: false', docker)
        self.assertNotIn('password:', docker)
        self.assertNotIn('packages: write', docker)
        self.assertIn('contents: read', docker)
        ci = (ROOT / '.github/workflows/ci.yml').read_text()
        self.assertIn('contents: read', ci)
        self.assertIn('Installed-wheel resources', ci)

    def test_docs_preserve_presentation_and_policy(self):
        readme = (ROOT / 'README.md').read_text()
        self.assertTrue(readme.startswith('# Nextcloud Talk Hermes Bridge\n'))
        for path in ['README.md', 'CHANGELOG.md']:
            self.assertNotRegex((ROOT / path).read_text(), r'(?i)unreleased|work in progress')
        self.assertNotIn('default `HERMES_TOOLSETS` includes `skills`', readme)
        policy = (ROOT / 'docs/operator-policy.md').read_text()
        for token in ['TALK_POLICY_USERS', 'intersection', 'profile', 'administrators',
                      'Logging off does not mean no conversation persistence',
                      'It is not selected by the public CLI execution path.']:
            self.assertIn(token, policy)

    def test_systemd_private_files_and_no_auto_bypass(self):
        unit = (ROOT / 'systemd/nextcloud-talk-hermes-bridge.service').read_text()
        self.assertIn('UMask=0077', unit)
        self.assertIn('NoNewPrivileges=true', unit)
        self.assertNotIn('HERMES_YOLO=1', unit)


if __name__ == '__main__':
    unittest.main()
