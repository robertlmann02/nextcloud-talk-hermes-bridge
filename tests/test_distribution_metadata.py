"""Distribution identity and secure example contracts, with no live credentials."""
from pathlib import Path
import re
import shlex
import os
import subprocess
import tempfile
import tomllib
import unittest
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
PRODUCT = "Nextcloud Talk Hermes Bridge"
REPOSITORY = "https://github.com/robertlmann02/nextcloud-talk-hermes-bridge"
SECURE = {"HERMES_YOLO": "0", "HERMES_ACCEPT_HOOKS": "0",
          "HERMES_TOOLSETS": "web,vision", "TALK_LOG_CONVERSATIONS": "0"}


class DistributionMetadataTests(unittest.TestCase):
    def test_example_can_be_loaded_by_documented_shell_command(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as home:
            result = subprocess.run(
                ["/bin/bash", "--noprofile", "--norc", "-ec",
                 'set -a; . "$1"; printf "%s\\n" "$HERMES_YOLO" "$HERMES_ACCEPT_HOOKS" "$HERMES_TOOLSETS" "$TALK_LOG_CONVERSATIONS"',
                 "example-config-test", str(ROOT / ".env.example")],
                env={"PATH": "/usr/bin:/bin", "HOME": home},
                capture_output=True, text=True, timeout=5,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["0", "0", "web,vision", "0"])

    def test_formal_product_identity_preserves_technical_identifiers(self):
        info = ET.parse(ROOT / "appinfo/info.xml").getroot()
        self.assertEqual(info.findtext("name"), PRODUCT)
        self.assertEqual(info.findtext("id"), "hermes_talk_bridge")
        self.assertEqual(info.findtext("author"), "Robert Mann")
        docker = (ROOT / "Dockerfile").read_text()
        self.assertIn(f'org.opencontainers.image.title="{PRODUCT}"', docker)
        self.assertIn("MannIndustries", docker)
        self.assertIn(PRODUCT, (ROOT / "systemd/nextcloud-talk-hermes-bridge.service").read_text())

    def test_package_metadata_and_tested_classifiers(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        self.assertEqual(project["name"], "nextcloud-talk-hermes-bridge")
        self.assertEqual(project["license"], "MIT")
        self.assertIn({"name": "Robert Mann"}, project["authors"])
        self.assertIn({"name": "MannIndustries"}, project["maintainers"])
        self.assertTrue(project["description"].startswith("Self-hosted AI integration connecting Nextcloud Talk with Hermes Agent"))
        for key in ("Repository", "Documentation", "Issues", "Changelog", "Security"):
            self.assertTrue(project["urls"][key].startswith(REPOSITORY))
        for keyword in ("nextcloud-talk", "hermes-agent", "self-hosted", "appapi"):
            self.assertIn(keyword, project["keywords"])
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        for version in ("3.11", "3.12", "3.13", "3.14"):
            self.assertIn(f"Programming Language :: Python :: {version}", project["classifiers"])
            self.assertIn(f"'{version}'", ci)

    def test_version_is_consistent_without_editorial_bump(self):
        version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
        self.assertEqual(version, "1.1.0")
        info = ET.parse(ROOT / "appinfo/info.xml").getroot()
        self.assertEqual(info.findtext("version"), version)
        self.assertEqual(info.findtext("external-app/docker-install/image-tag"), version)
        plugin = (ROOT / "hermes_plugins/nextcloud_talk/plugin.yaml").read_text()
        self.assertRegex(plugin, rf"(?m)^version: {re.escape(version)}$")
        self.assertIn(f'org.opencontainers.image.version="{version}"', (ROOT / "Dockerfile").read_text())
        package = (ROOT / "nextcloud_talk_hermes_bridge/__init__.py").read_text()
        self.assertRegex(package, rf'__version__\s*=\s*[\"\']{re.escape(version)}[\"\']')

    def test_secure_defaults_are_explicit_in_example_and_container(self):
        example = {}
        for line in (ROOT / ".env.example").read_text().splitlines():
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                example[key] = value
        docker = (ROOT / "Dockerfile").read_text().replace("\\\n", " ")
        defaults = {}
        for line in docker.splitlines():
            if line.startswith("ENV "):
                for field in shlex.split(line[4:]):
                    if "=" in field:
                        key, value = field.split("=", 1)
                        defaults[key] = value
        for key, value in SECURE.items():
            self.assertEqual(example.get(key), value, key)
            self.assertEqual(defaults.get(key), value, key)
        self.assertNotIn("--yolo", (ROOT / "systemd/nextcloud-talk-hermes-bridge.service").read_text())


if __name__ == "__main__":
    unittest.main()
