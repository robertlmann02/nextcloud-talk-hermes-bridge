"""Reject stale App Store payload hashes before a release tarball is built."""
import hashlib
import importlib.util
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location(
    "appstore_builder", Path(__file__).resolve().parents[1] / "scripts/build_appstore_package.py"
)
assert SPEC is not None and SPEC.loader is not None
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


class AppStorePayloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "appinfo").mkdir()
        (self.root / "appinfo/info.xml").write_text("<info><version>9.9.9</version></info>")
        (self.root / "README.md").write_text("Release test payload\n")

    def sign_hash_fixture(self):
        hashes = {
            str(p.relative_to(self.root)): hashlib.sha512(p.read_bytes()).hexdigest()
            for p in self.root.rglob("*") if p.is_file()
            and p != self.root / "appinfo/signature.json"
        }
        (self.root / "appinfo/signature.json").write_text(json.dumps({
            "hashes": hashes, "signature": "TEST-ONLY-NOT-A-RELEASE-SIGNATURE",
            "certificate": "TEST-ONLY-NOT-A-RELEASE-CERTIFICATE",
        }))

    def test_matching_staged_payload_hashes_are_accepted(self):
        self.sign_hash_fixture()
        builder.check_signature_hashes(self.root)

    def test_changed_payload_is_rejected(self):
        self.sign_hash_fixture()
        (self.root / "README.md").write_text("Changed after signing\n")
        with self.assertRaisesRegex(ValueError, "README.md"):
            builder.check_signature_hashes(self.root)

    def test_unlisted_payload_is_rejected(self):
        self.sign_hash_fixture()
        (self.root / "extra.txt").write_text("Must not be unsigned\n")
        with self.assertRaisesRegex(ValueError, "extra.txt"):
            builder.check_signature_hashes(self.root)

    def test_missing_signed_file_is_rejected(self):
        self.sign_hash_fixture()
        (self.root / "README.md").unlink()
        with self.assertRaisesRegex(ValueError, "README.md"):
            builder.check_signature_hashes(self.root)

    def test_unsigned_package_omits_any_stale_signature(self):
        self.sign_hash_fixture()
        (self.root / "README.md").write_text("Changed after signing\n")
        with mock.patch.object(builder, "ROOT", self.root), \
             mock.patch.object(sys, "argv", ["builder", "--allow-unsigned", "--output-dir", "out"]):
            builder.main()
        with tarfile.open(self.root / "out/hermes_talk_bridge-9.9.9.tar.gz") as archive:
            self.assertNotIn("hermes_talk_bridge/appinfo/signature.json", archive.getnames())


if __name__ == "__main__":
    unittest.main()
