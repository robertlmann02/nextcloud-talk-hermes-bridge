from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from nextcloud_talk_hermes_bridge import hermes_cron_install as installer


class InstallerUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "hermes"
        (self.repo / "cron").mkdir(parents=True)
        (self.repo / "cron/scheduler.py").write_text("# fixture only\n")
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "__init__.py").write_text("# fixture\n")
        (self.source / "adapter.py").write_text("VERSION = 2\n")
        (self.source / "plugin.yaml").write_text("name: nextcloud_talk-platform\nkind: platform\n")
        self.target = self.repo / "plugins/platforms/nextcloud_talk"
        self.mock = patch.object(installer, "_plugin_src", return_value=self.source)
        self.mock.start()
        self.addCleanup(self.mock.stop)

    def old(self):
        self.target.mkdir(parents=True)
        (self.target / "adapter.py").write_text("VERSION = 1\n")
        (self.target / "operator.conf").write_text("keep explicit settings\n")

    def backups(self):
        return sorted((self.target.parent / ".nextcloud_talk-backups").glob("backup-*/nextcloud_talk"))

    def test_cli_defaults_to_no_writes(self):
        installer.main(["--hermes-repo", str(self.repo)])
        self.assertFalse((self.repo / "plugins").exists())

    def test_dry_run_preserves_existing_bytes(self):
        self.old()
        before = installer._inventory(self.target)
        installer.install(self.repo, dry_run=True)
        self.assertEqual(installer._inventory(self.target), before)
        self.assertFalse((self.target.parent / ".nextcloud_talk-install.lock").exists())

    def test_apply_fresh_private_install(self):
        installer.main(["--hermes-repo", str(self.repo), "--apply"])
        self.assertEqual((self.target / "adapter.py").read_text(), "VERSION = 2\n")
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.target / "adapter.py").stat().st_mode & 0o777, 0o600)

    def test_upgrade_preserves_extras_and_private_backup(self):
        self.old()
        before = installer._inventory(self.target)
        installer.install(self.repo)
        self.assertEqual((self.target / "operator.conf").read_text(), "keep explicit settings\n")
        self.assertEqual(installer._inventory(self.backups()[0]), before)
        self.assertEqual(self.backups()[0].parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.backups()[0].parent.parent.stat().st_mode & 0o777, 0o700)

    def test_repeat_install_is_idempotent(self):
        self.old()
        installer.install(self.repo)
        before = installer._inventory(self.target)
        count = len(self.backups())
        installer.install(self.repo)
        self.assertEqual(installer._inventory(self.target), before)
        self.assertEqual(len(self.backups()), count)

    def test_invalid_source_leaves_original(self):
        self.old()
        before = installer._inventory(self.target)
        (self.source / "adapter.py").write_text("this is ( invalid")
        with self.assertRaises(SyntaxError):
            installer.install(self.repo)
        self.assertEqual(installer._inventory(self.target), before)

    def test_symlink_source_rejected(self):
        (self.source / "link").symlink_to(self.repo / "cron/scheduler.py")
        with self.assertRaises(ValueError):
            installer.install(self.repo)
        self.assertFalse(self.target.exists())

    def test_symlink_target_rejected(self):
        self.target.parent.mkdir(parents=True)
        self.target.symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(ValueError):
            installer.install(self.repo)

    def test_symlink_parent_rejected(self):
        (self.root / "elsewhere").mkdir()
        (self.repo / "plugins").symlink_to(self.root / "elsewhere", target_is_directory=True)
        with self.assertRaises(ValueError):
            installer.install(self.repo)

    def test_publish_failure_restores_exact_old_tree(self):
        self.old()
        before = installer._inventory(self.target)
        original = Path.rename

        def rename(path, destination):
            if path.name.startswith(".nextcloud_talk-stage-"):
                raise OSError("injected publish failure")
            return original(path, destination)

        with patch.object(Path, "rename", rename), self.assertRaises(OSError):
            installer.install(self.repo)
        self.assertEqual(installer._inventory(self.target), before)
        self.assertFalse(list(self.target.parent.glob(".nextcloud_talk-stage-*")))

    def test_postpublish_verification_failure_rolls_back(self):
        self.old()
        before = installer._inventory(self.target)
        original = installer._verify

        def verify(path):
            if path == self.target:
                raise ValueError("injected readback failure")
            return original(path)

        with patch.object(installer, "_verify", verify), self.assertRaises(ValueError):
            installer.install(self.repo)
        self.assertEqual(installer._inventory(self.target), before)

    def test_rollback_restores_exact_snapshot_and_saves_current(self):
        # A complete prior plugin is required for rollback validation.
        installer.install(self.repo)
        (self.target / "adapter.py").write_text("VERSION = 1\n")
        before = installer._inventory(self.target)
        installer.install(self.repo)
        backup = self.backups()[0]
        installer.rollback(self.repo, backup)
        self.assertEqual((self.target / "adapter.py").read_text(), "VERSION = 2\n")
        installer.rollback(self.repo, backup, dry_run=False)
        self.assertEqual(installer._inventory(self.target), before)
        self.assertEqual(len(self.backups()), 2)

    def test_rollback_rejects_arbitrary_source(self):
        with self.assertRaises(ValueError):
            installer.rollback(self.repo, self.source, dry_run=False)

    def test_no_config_or_environment_changes(self):
        config = self.repo / "config.yaml"
        config.write_text("plugins: operator-owned\n")
        before = dict(os.environ)
        installer.install(self.repo)
        self.assertEqual(config.read_text(), "plugins: operator-owned\n")
        self.assertEqual(dict(os.environ), before)

    def test_wheel_resources_and_versions_declared(self):
        import tomllib
        root = Path(__file__).resolve().parents[1]
        meta = tomllib.loads((root / "pyproject.toml").read_text())
        self.assertEqual(meta["project"]["version"], "1.1.0")
        self.assertIn("plugin.yaml", meta["tool"]["setuptools"]["package-data"]["hermes_plugins.nextcloud_talk"])
        self.assertIn("COPY hermes_plugins", (root / "Dockerfile").read_text())


if __name__ == "__main__":
    unittest.main()
