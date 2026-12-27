"""Render public configuration and an optional same-origin reader font."""
import json
import os
from pathlib import Path
import shutil
import sys

from site_config import load_config

# Register without calling load(). The browser fetches only for matching text.
# Use the existing computed stack so each frontend keeps its own fallback fonts.
FONT_SCRIPT = """
if (window.FontFace && document.fonts) {
  document.fonts.add(new FontFace('DialectRareHan', 'url(/rare-han.woff2) format("woff2")', {
    unicodeRange: 'U+20000-2A6DF,U+2A700-2EE5F,U+30000-323AF', display: 'swap'
  }));
  document.addEventListener('DOMContentLoaded', function () {
    document.body.style.fontFamily = 'DialectRareHan, ' + getComputedStyle(document.body).fontFamily;
  });
}
"""


def publish_font(source, target):
    # Never serve the mounted directory, symlinks or a stale copy after restart.
    target.unlink(missing_ok=True)
    try:
        if source.is_symlink() or not source.is_file():
            return False
        with source.open("rb") as stream:
            header = stream.read(48)
            if (len(header) != 48 or header[:4] != b"wOF2"
                    or int.from_bytes(header[8:12], "big") != os.fstat(stream.fileno()).st_size):
                print("忽略无效的 rare-han.woff2 文件头或长度", file=sys.stderr)
                return False
            with target.open("wb") as output:
                output.write(header)
                shutil.copyfileobj(stream, output)
    except OSError:
        target.unlink(missing_ok=True)
        print("无法读取或发布 rare-han.woff2，继续使用系统字体", file=sys.stderr)
        return False
    return True


def render(site, font, output):
    config = load_config(site)
    for key in ("name", "shortName", "dialect", "apiBase", "features", "contentSource"):
        if key not in config:
            raise ValueError("missing public site field: " + key)
    script = "window.__DICTIONARY_CONFIG__=" + json.dumps(config, ensure_ascii=True).replace("<", "\\u003c") + ";\n"
    if publish_font(font, output / "rare-han.woff2"):
        script += FONT_SCRIPT
    (output / "site-config.js").write_text(script)


if __name__ == "__main__":
    render(os.environ.get("DICTIONARY_CONFIG", "/config/site.json"),
           Path("/opt/dictionary-fonts/rare-han.woff2"), Path("/tmp"))
