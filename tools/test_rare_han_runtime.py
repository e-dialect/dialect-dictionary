"""Website startup must not require a font or publish arbitrary files."""
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "apps/backend/hinghwa-dict-backend/HinghwaDict"
with patch.object(sys, "path", [str(CONFIG), *sys.path]):
    website = runpy.run_path(str(ROOT / "ops/docker/website-config.py"))


class FontRuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.font = self.root / "source.woff2"
        self.public = self.root / "rare-han.woff2"

    def render(self):
        website["render"](ROOT / "config/examples/coast.json", self.font, self.root)
        return (self.root / "site-config.js").read_text()

    def test_default_and_invalid_inputs_leave_only_site_config(self):
        default = self.render()
        self.assertTrue(default.startswith("window.__DICTIONARY_CONFIG__="))
        self.assertNotIn("FontFace", default)
        for content in (b"", b"wOF2", b"not a font" * 10, b"wOF2" + bytes(60)):
            self.font.write_bytes(content)
            with redirect_stderr(StringIO()):
                self.assertEqual(self.render(), default)
            self.assertFalse(self.public.exists())

    def test_inaccessible_optional_mount_does_not_block_startup(self):
        with patch.object(Path, "is_symlink", side_effect=PermissionError), redirect_stderr(StringIO()):
            self.assertNotIn("FontFace", self.render())
        self.assertFalse(self.public.exists())

    def test_only_fixed_local_font_is_registered_and_removal_clears_copy(self):
        # Header fixture only. Actual decoding is checked with Chrome.
        data = b"wOF2" + bytes(4) + (64).to_bytes(4, "big") + bytes(52)
        self.font.write_bytes(data)
        script = self.render()
        self.assertEqual(self.public.read_bytes(), data)
        self.assertIn("url(/rare-han.woff2)", script)
        self.assertIn("U+20000-2A6DF,U+2A700-2EE5F,U+30000-323AF", script)
        self.assertNotIn(str(self.root), script)
        self.assertNotIn(".load()", script)
        self.font.unlink()
        (self.root / "private").write_bytes(data)
        self.font.symlink_to(self.root / "private")
        self.assertNotIn("FontFace", self.render())
        self.assertFalse(self.public.exists())

    def test_both_servers_use_exact_font_route_outside_spa(self):
        for name in ("nginx.conf", "nginx.traefik.conf"):
            conf = (ROOT / "ops/docker" / name).read_text()
            self.assertIn("location = /rare-han.woff2", conf)
            self.assertIn("alias /tmp/rare-han.woff2", conf)
            self.assertNotIn("alias /opt/dictionary-fonts", conf)
