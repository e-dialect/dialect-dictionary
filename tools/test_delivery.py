"""Meaningful offline snapshot failure/success checks with synthetic-only data."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from offline_snapshot import backup, restore, file_hash
from verify_package import verify


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.data = self.root / "data"
        self.config = self.root / "config"
        self.data.mkdir()
        self.config.mkdir()
        with contextlib.closing(sqlite3.connect(self.data / "dictionary.sqlite3")) as db, db:
            db.executescript("CREATE TABLE words(id INTEGER PRIMARY KEY, text TEXT); CREATE TABLE audio(word_id INTEGER REFERENCES words(id), source TEXT); INSERT INTO words VALUES(7,'合成词'); INSERT INTO audio VALUES(7,'/api/media/synthetic.wav');")
        (self.data / "media").mkdir()
        (self.data / "media/synthetic.wav").write_bytes(b"synthetic-unit-test-media")
        (self.config / "site.json").write_text(json.dumps({"name": "合成词典", "contentSource": {"license": "CC0-1.0"}}))
        (self.config / "feature-policy.example.json").write_text('{"enabled":false}')
        self.release = self.root / "RELEASE.json"
        self.release.write_text('{"version":"synthetic-only"}')
        self.archive = self.root / "snapshot.tar.gz"
        self.output = contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)

    def make(self):
        backup(self.data, self.config, self.release, self.archive)

    def run_check(self, *arguments, success=True):
        command = Path(__file__).resolve().parents[1] / "dictionary"
        scratch = self.root / "scratch"
        scratch.mkdir(exist_ok=True)
        # No Docker, project config, or working-directory dependency.
        result = subprocess.run([sys.executable, str(command), "verify-backup", *arguments],
                                cwd=self.root, capture_output=True, text=True,
                                env=dict(os.environ, PATH="", TMPDIR=str(scratch)))
        self.assertEqual(result.returncode == 0, success, result.stderr)
        self.assertEqual(list(scratch.iterdir()), [])
        self.assertNotIn("Traceback", result.stderr)
        if not success:
            self.assertEqual(result.stdout, "")
        return result

    def test_offline_cli_legacy_read_only_and_expected_receipt(self):
        self.make()
        moved = self.archive.rename(self.root / "词典 快照.tar.gz")
        digest = file_hash(moved)
        result = self.run_check(moved.name, "--sha256", digest.upper())
        report = json.loads(result.stdout)
        self.assertEqual(report["sha256"], digest)
        self.assertTrue(report["externalChecksumVerified"])
        self.assertIsNone(report["effectiveConfig"])
        self.assertIn("旧版快照", result.stderr)
        self.assertNotIn("synthetic.wav", result.stdout + result.stderr)
        self.assertFalse((self.root / ".env").exists())
        for args in [("--sha256", "0" * 64), ("--sha256", "ABC"), ("--sha", digest), ("--traefik",)]:
            self.run_check(moved.name, *args, success=False)
        self.assertEqual(file_hash(moved), digest)
        self.run_check("unknown.tar.gz", success=False)

    def test_offline_cli_current_distinguishes_missing_policy_and_unconfirmed_receipt(self):
        site = self.config / "site.json"
        policy = self.config / "feature-policy.example.json"
        backup(self.data, None, self.release, self.archive, site=site, policy=policy)
        result = self.run_check(self.archive)
        report = json.loads(result.stdout)
        self.assertEqual(report["effectiveConfig"]["policy"], "config/feature-policy.json")
        self.assertFalse(report["externalChecksumVerified"])
        self.assertIn("未核对外部回执", result.stderr)
        closed = self.root / "closed.tar.gz"
        backup(self.data, None, self.release, closed, site=site, policy=self.root / "missing", allow_missing_policy=True)
        self.assertIn("缺失策略", self.run_check(closed).stderr)

    def test_gzip_trailer_required_even_if_inventory_is_readable(self):
        self.make()
        self.archive.write_bytes(self.archive.read_bytes()[:-4])
        self.run_check(self.archive, success=False)
        target = self.root / "restored"
        with self.assertRaises(EOFError):
            restore(self.archive, target)
        self.assertFalse(target.exists())

    def test_no_private_path_in_failure(self):
        changed = self.rewrite(lambda member, content: (member, b"changed" if member.name.endswith(".wav") else content))
        self.assertNotIn("synthetic.wav", self.run_check(changed, success=False).stderr)

    def test_reject_bad_inventory_shape(self):
        changed = self.rewrite(lambda member, content: (member, b"[]" if member.name == "SNAPSHOT.json" else content))
        self.run_check(changed, success=False)

    def test_database_examined_even_when_all_member_hashes_match(self):
        broken = self.root / "broken.sqlite3"
        with contextlib.closing(sqlite3.connect(broken)) as db, db:
            db.executescript("CREATE TABLE words(id INTEGER PRIMARY KEY); CREATE TABLE audio(word_id INTEGER REFERENCES words(id)); INSERT INTO audio VALUES(99);")
        for data in (b"", b"not a database", broken.read_bytes()):
            def corrupt(member, content):
                if member.name == "data/dictionary.sqlite3":
                    content = data
                if member.name == "SNAPSHOT.json":
                    metadata = json.loads(content)
                    metadata["files"]["data/dictionary.sqlite3"] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                    content = json.dumps(metadata).encode()
                return member, content
            changed = self.rewrite(corrupt)
            result = self.run_check(changed, "--sha256", file_hash(changed), success=False)
            self.assertIn("SQLite", result.stderr)
            self.archive.unlink()

    def test_roundtrip_content_media_config_and_version(self):
        self.make()
        target = self.root / "restored"
        restore(self.archive, target)
        for name in ["data/media/synthetic.wav", "config/site.json", "config/feature-policy.example.json", "RELEASE.json"]:
            self.assertEqual(file_hash(target / name), file_hash(self.root / name))
        with contextlib.closing(sqlite3.connect(target / "data/dictionary.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT text FROM words WHERE id=7").fetchone(), ("合成词",))
        self.assertEqual(self.archive.stat().st_mode & 0o777, 0o600)

    def test_separate_effective_files_and_intentionally_absent_policy(self):
        site = self.config / "community.json"
        site.write_text('{"name":"社区词典"}')
        policy = self.root / "custom-rule.json"
        policy.write_text('{"enabled":false}')
        backup(self.data, None, self.release, self.archive, site=site, policy=policy)
        target = self.root / "separate"
        restore(self.archive, target)
        for name, original in [("site.json", site), ("feature-policy.json", policy)]:
            self.assertEqual((target / "config" / name).read_bytes(), original.read_bytes())
        policy.unlink()
        absent = self.root / "absent.tar.gz"
        with self.assertRaisesRegex(ValueError, "Missing effective"):
            backup(self.data, None, self.release, absent, site=site, policy=policy)
        backup(self.data, None, self.release, absent, site=site, policy=policy, allow_missing_policy=True)
        restore(absent, self.root / "closed")
        self.assertFalse((self.root / "closed/config/feature-policy.json").exists())
        manifest = json.loads((self.root / "closed/SNAPSHOT.json").read_text())
        self.assertIsNone(manifest["effectiveConfig"]["policy"])

    def test_legacy_directory_refuses_an_inactive_example_policy(self):
        active = self.root / 'active-policy.json'
        active.write_text('{"enabled":true}')
        with patch.dict('os.environ', FEATURE_POLICY_PATH=str(active)):
            with self.assertRaisesRegex(ValueError, 'differs from the effective'):
                self.make()
        self.assertFalse(self.archive.exists())

    def test_no_backup_or_restore_overwrite(self):
        self.make()
        before = self.archive.read_bytes()
        with self.assertRaises(FileExistsError):
            self.make()
        self.assertEqual(self.archive.read_bytes(), before)
        with self.assertRaises(ValueError):
            restore(self.archive, self.data)

    def rewrite(self, transform):
        self.make()
        altered = self.root / "altered.tar.gz"
        with tarfile.open(self.archive) as source, tarfile.open(altered, "w:gz") as output:
            for member in source.getmembers():
                content = source.extractfile(member).read()
                member, content = transform(member, content)
                member.size = len(content)
                output.addfile(member, io.BytesIO(content))
        return altered

    def test_tamper_detected_before_target_created(self):
        changed = self.rewrite(lambda member, content: (member, b"changed" if member.name == "config/site.json" else content))
        target = self.root / "restored"
        with self.assertRaisesRegex(ValueError, "checksum"):
            restore(changed, target)
        self.assertFalse(target.exists())

    def test_traversal_and_links_rejected(self):
        def unsafe(member, content):
            if member.name == "config/site.json":
                member.name = "../escape.json"
            return member, content
        changed = self.rewrite(unsafe)
        self.run_check(changed, success=False)
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            restore(changed, self.root / "restored")
        self.assertFalse((self.root / "restored").exists())
        (self.data / "linked").symlink_to(self.config / "site.json")
        with self.assertRaisesRegex(ValueError, "Symlinks"):
            backup(self.data, self.config, self.release, self.root / "linked.tar.gz")

    def test_foreign_key_damage_rejected(self):
        with contextlib.closing(sqlite3.connect(self.data / "dictionary.sqlite3")) as db, db:
            db.execute("INSERT INTO audio VALUES(99,'missing')")
        with self.assertRaisesRegex(ValueError, "foreign key"):
            self.make()
        self.assertFalse(self.archive.exists())

    def package_manifest(self):
        (self.root / "MANIFEST.json").write_text(json.dumps({"files": [{"path": "RELEASE.json", "bytes": self.release.stat().st_size, "sha256": file_hash(self.release)}]}))

    def test_changed_delivery_source_detected(self):
        self.package_manifest()
        self.release.write_text('{"version":"changed"}')
        with self.assertRaisesRegex(ValueError, "Changed"):
            verify(self.root)

    def test_delivery_path_traversal_rejected(self):
        (self.root / "MANIFEST.json").write_text(json.dumps({"files": [{"path": "../outside", "bytes": 0, "sha256": hashlib.sha256(b'').hexdigest()}]}))
        with self.assertRaisesRegex(ValueError, "Invalid"):
            verify(self.root)


if __name__ == "__main__":
    unittest.main()
