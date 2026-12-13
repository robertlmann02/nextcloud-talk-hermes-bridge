"""Focused offline contracts for the documentation gate; no installed dependencies."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import check_documentation as quality


class DocumentationQualityTests(unittest.TestCase):
    def check_fixture(self, documents):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            files = []
            for name, text in documents.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                files.append(path)
            with patch.object(quality, "REQUIRED_DOCS", ()):
                return quality.check(root, files)

    def test_links_and_anchors(self):
        self.assertEqual(self.check_fixture({
            "README.md": '# Readme\n[ok](docs/page.md#hello-world)\n[query](docs/page.md?plain=1#hello-world)\n[external](https://example.invalid/x)\n![image](asset.svg)\n[ref][page]\n[page]: docs/page.md#explicit\n',
            "docs/page.md": '# Hello `world`!\n<a id="explicit"></a>\n',
            "asset.svg": '<svg/>',
        }), [])

    def test_badge_wrappers_and_reference_titles(self):
        self.assertEqual(self.check_fixture({'README.md': '# Readme\n[![badge](https://example.invalid/badge.svg)](missing.md)\n'}), ['README.md:2: missing-link-target'])
        self.assertEqual(self.check_fixture({'README.md': '# Readme\n[ok][page]\n[page]: <docs/page.md#page> "Title"\n', 'docs/page.md': '# Page\n'}), [])

    def test_broken_links_report_only_location_and_category(self):
        issues = self.check_fixture({"README.md": '# Readme\n[bad](missing.md)\n[bad](#absent)\n[bad][unknown]\n[bad](../private.md)\n'})
        self.assertEqual(issues, [
            "README.md:2: missing-link-target", "README.md:3: missing-link-anchor",
            "README.md:4: undefined-link-reference", "README.md:5: link-outside-repository",
        ])

    def test_fences_comments_and_inline_code_are_not_links_or_headings(self):
        self.assertEqual(self.check_fixture({"README.md": '# Readme\n```sh\n# Readme\n[bad](missing.md)\n```\n~~~markdown\n[bad](missing.md)\n~~~\n<!-- [bad](missing.md) -->\n`[bad](missing.md)`\n    [bad](missing.md)\n'}), [])

    def test_duplicate_headings_and_github_suffix_collisions(self):
        self.assertEqual(quality.anchors('# A\n## A\n## A-1\n## A\n'), {'a', 'a-1', 'a-1-1', 'a-2'})
        self.assertIn('README.md:3: duplicate-heading', self.check_fixture({'README.md': '# Readme\n## Repeat\n## Repeat\n'}))
        self.assertEqual(self.check_fixture({'CHANGELOG.md': '# Changes\n## 2\n### Added\n## 1\n### Added\n'}), [])
        self.assertIn('CHANGELOG.md:5: duplicate-heading', self.check_fixture({'CHANGELOG.md': '# Changes\n## 2\n### Added\n### Fixed\n### Added\n'}))

    def test_setext_unicode_and_url_encoded_links(self):
        self.assertEqual(self.check_fixture({'README.md': '# Readme\n[unicode](docs/page.md#caf%C3%A9)\n[paren](docs/page.md#api-call)\n', 'docs/page.md': 'Café\n====\n## API (call)\n'}), [])

    def test_required_docs_and_filename_convention(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIn('docs/documentation-style-guide.md:1: missing-required-document', quality.check(Path(directory), []))
        self.assertIn('docs/Bad_Name.md:1: noncanonical-document-name', self.check_fixture({'docs/Bad_Name.md': '# Document\n'}))

    def test_product_spelling_and_lightweight_formatting(self):
        issues = self.check_fixture({'README.md': '# Product\nNextCloud Talk Hermes Bridge\n##Heading\nText \n'})
        self.assertEqual(issues, ['README.md:2: inconsistent-product-name', 'README.md:3: malformed-heading', 'README.md:4: trailing-whitespace'])
        self.assertEqual(self.check_fixture({'README.md': '# Nextcloud Talk Hermes Bridge\nA hard break  \n```python\nnextcloud_talk_hermes_bridge = True\n```\n'}), [])

    def test_privacy_and_credentials_are_not_printed(self):
        account = 'robertlmann0' + '2'
        text = '# Readme\n```env\nTALK_BOT_SECRET=NonPlaceholderCredential783\nHOME=/home/' + account + '/private\n```\n'
        issues = self.check_fixture({'README.md': text})
        self.assertEqual(issues, ['README.md:3: credential-assignment', 'README.md:4: personal-home-path'])
        self.assertFalse(any('NonPlaceholderCredential783' in issue for issue in issues))

    def test_explicit_placeholders_hashes_signatures_and_api_names_are_not_credentials(self):
        safe = '\n'.join([
            'TALK_BOT_SECRET=replace-with-your-secret', 'API_KEY=${API_KEY}',
            'PASSWORD=<password>', 'NEXTCLOUD_AI_SSH_AUTH=password',
            'registerExAppTalkBot() uses a generated secret.',
            'A bearer token is required.', 'Secret: the configured secret.',
            'Authorization: Bearer $TALK_DELIVER_SECRET',
            'Authorization: Bearer <your-token>',
            'revision="' + 'a' * 40 + '"', 'sha256=' + 'b' * 64,
            '"signature": "' + 'aB7/' * 120 + '"',
            '-----BEGIN CERTIFICATE-----', 'get_secret(config.secret)',
        ])
        self.assertEqual(quality.privacy_findings(safe), [])

    def test_realistic_credentials_and_keys_are_detected(self):
        samples = [
            '"secret": "NeverPublishValue783"',
            'Authorization: Bearer NeverPublishValue783',
            '"Authorization": "Bearer NeverPublishValue783"',
            '-----BEGIN OPENSSH PRIVATE KEY-----',
            'token=' + 'ghp_' + 'a' * 36,
            'aws=' + 'AKIA' + 'A' * 16,
            'https://user:NeverPublishValue783@service.invalid',
        ]
        for sample in samples:
            with self.subTest(category=sample.split(':', 1)[0][:12]):
                self.assertTrue(quality.privacy_findings(sample))


if __name__ == '__main__':
    unittest.main()
