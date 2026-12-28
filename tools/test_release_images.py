"""Small, synthetic Docker layer regressions. No Docker process or package downloads."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

if __package__:
    from . import release_images as images
else:
    import release_images as images


def tar_bytes(files, mode="w"):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode=mode) as tar:
        for name, data in files:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return stream.getvalue()


def layer(files):
    return tarfile.open(fileobj=io.BytesIO(tar_bytes(files)), mode="r:")


def synthetic_bundle(prefixes):
    backend = [(images.DPKG, b"Package: demo\nVersion: 1\nArchitecture: amd64\nStatus: install ok installed\n"),
               ("usr/bin/ffmpeg", b"fixture")]
    for prefix in prefixes:
        backend.extend([(prefix + "demo.dist-info/METADATA", b"Name: demo\nVersion: 1\n"),
                        (prefix + "demo.dist-info/RECORD", b"demo.py,,\n")])
    website = [(images.APK, b"P:demo\nV:1\n"), (images.WEB + "index.html", b"web"),
               (images.WEB + "mobile/index.html", b"h5")]
    record = {"schemaVersion": 2, "images": {}, "archives": {}}
    files = []
    for service, contents in (("backend", backend), ("website", website)):
        data = tar_bytes(contents)
        config = json.dumps({"os": "linux", "architecture": "amd64", "config": {"Env": []},
                             "rootfs": {"diff_ids": ["sha256:" + hashlib.sha256(data).hexdigest()]}}).encode()
        manifest = json.dumps([{"Config": "config.json", "Layers": ["layer.tar"]}]).encode()
        archive = tar_bytes([("manifest.json", manifest), ("config.json", config), ("layer.tar", data)])
        name = service + ".tar"
        files.append((images.PREFIX + name, archive))
        record["images"][service] = {"id": "sha256:" + hashlib.sha256(config).hexdigest(), "platform": "linux/amd64"}
        record["archives"][service] = {"file": name, "bytes": len(archive), "sha256": hashlib.sha256(archive).hexdigest()}
    files.append((images.PREFIX + "images.json", json.dumps(record).encode()))
    return tar_bytes(files, "w:gz")


class ReleaseImageTests(unittest.TestCase):
    def test_inventory_cli_and_mixed_layout_rejection(self):
        with tempfile.TemporaryDirectory() as d:
            bundle, out = Path(d) / "site.tar.gz", Path(d) / "inventory"
            command = [sys.executable, "-B", images.__file__, bundle, out]
            bundle.write_bytes(synthetic_bundle([images.SITES[1]]))
            result = subprocess.run(command, capture_output=True, text=True, check=True)
            self.assertIn("BLOCKED", result.stdout)
            summary = json.loads((out / "image-summary.json").read_text())
            self.assertEqual([img["service"] for img in summary["images"]], ["backend", "website"])
            self.assertTrue(summary["blockers"])
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            bundle.write_bytes(synthetic_bundle(images.SITES))
            with self.assertRaisesRegex(ValueError, "mixed Python"):
                images.scan_images(bundle, Path(d) / "mixed")

    def test_both_cpython_runtimes_are_inventoried(self):
        for version in ("3.10", "3.12"):
            name = f"usr/local/lib/python{version}/site-packages/pkg.dist-info/METADATA"
            self.assertTrue(images._metadata(name))
            fs = {name: {"_data": b"Name: pkg\nVersion: 1\n"}, f"usr/local/bin/python{version}": {}}
            packages, _, _ = images._packages(fs, {"PYTHON_VERSION": version + ".1"})
            self.assertEqual({p["manager"] for p in packages}, {"image_env", "pip"})

    def test_whiteouts_and_notice_bytes_survive_history(self):
        fs = {}
        ledger = io.StringIO()
        with tempfile.TemporaryDirectory() as d:
            docs = Path(d)
            with layer([("dir/COPYING", b"original"), ("dir/old", b"a"), ("gone", b"b")]) as old:
                images._overlay(fs, old, 0, ledger, docs)
            with layer([("dir/new", b"c"), ("dir/.wh..wh..opq", b""), (".wh.gone", b""),
                        ("pkg/LICENSE", b"original"), ("pkg/LICENSE.txt", b"new"),
                        ("licenses/not_legal_text.py", b"skip")]) as new:
                stats = images._overlay(fs, new, 1, ledger, docs)
            self.assertEqual(stats["hidden_entries"], 3)
            self.assertEqual(set(fs), {"dir/new", "pkg/LICENSE", "pkg/LICENSE.txt", "licenses/not_legal_text.py"})
            self.assertEqual({p.read_bytes() for p in docs.iterdir()}, {b"original", b"new"})
            for entry in map(json.loads, ledger.getvalue().splitlines()):
                if entry.get("document"):
                    sha = entry["sha256"]
                    self.assertEqual(hashlib.sha256((docs / sha).read_bytes()).hexdigest(), sha)

    def test_only_selected_public_assets_are_staged(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            staged = out / "web-content"
            staged.mkdir()
            with layer([(images.WEB + "app.js", b"fixture"), ("other/app.js", b"excluded"),
                        (images.WEB + "private.db", b"excluded")]) as t:
                images._overlay({}, t, 0, io.StringIO(), out, staged)
            self.assertEqual([p.read_bytes() for p in staged.iterdir()], [b"fixture"])

    def test_bad_layer_members_rejected(self):
        for files in [[("../invalid", b"doc")], [("a", b"a"), ("a", b"again")], [(".wh.path", b"x")]]:
            with self.subTest(files=files), tempfile.TemporaryDirectory() as d, layer(files) as t:
                with self.assertRaises(ValueError):
                    images._overlay({}, t, 0, io.StringIO(), Path(d))

    def test_unmatched_package_declarations_are_not_documents(self):
        fs = {images.APK: {"_data": b"P:demo\nV:1\nL:Example\nF:bin\nR:demo\n\nP:no-license\nV:2\n"}}
        items, owners, _ = images._packages(fs, {})
        self.assertEqual([p["evidence"] for p in items], ["metadata_only", "unknown"])
        self.assertEqual(owners["bin/demo"], "apk:demo@1")

    def test_apk_source_revision_is_a_locator_not_a_license(self):
        raw = (b"P:libfixture\nV:1-r0\no:fixture\nA:x86_64\nL:MIT\nc:" + b"a" * 40 +
               b"\nC:unrelated-checksum\n\nP:vendor\nV:2\nc:\n\nP:bad\nV:1\nc:no\n")
        rows, _, _ = images._packages({images.APK: {"_data": raw}}, {})
        self.assertEqual(rows[0]["source"], {"origin": "fixture", "version": "1-r0",
                         "revision": "a" * 40, "architecture": "x86_64"})
        self.assertEqual(rows[0]["evidence"], "metadata_only")
        for row in rows[1:]:
            self.assertIsNone(row["source"]["revision"])
            self.assertIsNone(row["source"]["origin"])

    def test_debian_source_preserves_epoch_and_source_version(self):
        raw = (b"Package: libdemo\nSource: demo (7:1.1-2)\nVersion: 7:1.1-2+b1\n"
               b"Architecture: amd64\nStatus: install ok installed\n\n"
               b"Package: plain\nVersion: 3\nArchitecture: all\nStatus: install ok installed\n")
        rows, _, _ = images._packages({images.DPKG: {"_data": raw}}, {})
        self.assertEqual(rows[0]["source"], {"origin": "demo", "version": "7:1.1-2", "architecture": "amd64"})
        self.assertEqual(rows[1]["source"], {"origin": "plain", "version": "3", "architecture": "all"})
        self.assertEqual(rows[0]["evidence"], "unknown")

    def test_wrong_diff_id_rejected_before_overlay(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            config = json.dumps({"config": {"Env": []}, "rootfs": {"diff_ids": ["sha256:" + "0" * 64]}})
            manifest = json.dumps([{"Config": "config.json", "Layers": ["test-layer.tar"]}])
            archive = root / "test.tar"
            with tarfile.open(archive, "w") as tar:
                for name, data in [("config.json", config), ("manifest.json", manifest), ("test-layer.tar", "x")]:
                    member = tarfile.TarInfo(name)
                    member.size = len(data)
                    tar.addfile(member, io.BytesIO(data.encode()))
            with self.assertRaisesRegex(ValueError, "diff ID"):
                images._scan(archive, "website", {}, root)
