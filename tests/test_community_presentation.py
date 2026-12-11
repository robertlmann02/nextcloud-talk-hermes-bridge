"""Documentation-only public presentation contracts; no runtime or live services."""
from pathlib import Path
import tomllib
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


class CommunityPresentationTests(unittest.TestCase):
    def test_identity_and_version(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        self.assertEqual(project["version"], "1.1.0")
        self.assertEqual(project["license"], "MIT")
        self.assertIn({"name": "MannIndustries"}, project["maintainers"])
        self.assertIn({"name": "Robert Mann"}, project["authors"])
        info = ET.parse(ROOT / "appinfo/info.xml").getroot()
        self.assertEqual(info.findtext("author"), "Robert Mann")
        self.assertIn("persistent memory", info.findtext("summary") or "")
        self.assertIn("not endorsed", info.findtext("description") or "")

    def test_public_report_privacy_guidance(self):
        for name in ["bug_report.yml", "feature_request.yml", "support.yml"]:
            text = (ROOT / ".github/ISSUE_TEMPLATE" / name).read_text()
            for token in ["credentials", "private URLs", "conversations", "unredacted logs", "SECURITY.md"]:
                self.assertIn(token, text)
        for name in ["CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "SECURITY.md"]:
            self.assertTrue((ROOT / name).is_file())
        policy = (ROOT / "SECURITY.md").read_text()
        self.assertIn("security/advisories/new", policy)
        self.assertNotIn("not currently enabled", policy)

    def test_changelog_categories(self):
        text = (ROOT / "CHANGELOG.md").read_text()
        for section in ["Added", "Changed", "Fixed", "Security"]:
            self.assertIn("### " + section, text)
        self.assertIn("## 0.1.4 - 2026-06-17", text)
        self.assertIn("## 1.1.0", text)

    def test_distribution_boundaries_are_explicit(self):
        text = (ROOT / "EXAPP_SUBMISSION.md").read_text()
        for token in ["not wired", "not a ready-to-run", "unsigned", "historical assets", "integrity:check-app"]:
            self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main()
