"""Exercise the offline scanner with synthetic inputs and no installed fonts."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "tools/fonts/scan_rare_han.py"
HEADER = "编号\t普通话\t方言\t发音\t注释\n"


class RareHanTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def scan(self, *args, status=0):
        result = subprocess.run([sys.executable, str(CLI), *args], cwd=self.root,
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, status, result.stderr)
        if not status:
            self.assertEqual(result.stderr, '')
        else:
            self.assertEqual(result.stdout, "")
            self.assertNotIn("Traceback", result.stderr)
            self.assertNotIn(str(self.root), result.stderr)
            self.assertNotIn("私有测试", result.stderr)
        return result.stdout

    def test_block_edges_sorted_deduplicated_without_gaps(self):
        limits = [0x20000, 0x2A6DF, 0x2A700, 0x2B73F, 0x2B740, 0x2B81F,
                  0x2B820, 0x2CEAF, 0x2CEB0, 0x2EBEF, 0x2EBF0, 0x2EE5F,
                  0x30000, 0x3134F, 0x31350, 0x323AF]
        others = [0x1FFFF, 0x2A6E0, 0x2A6FF, 0x2EE60, 0x2F800, 0x2FFFF, 0x323B0]
        text = "".join(map(chr, others + limits[::-1] + limits)) + "〇□㐀常用字😀"
        (self.root / "sample.txt").write_text(text, encoding="utf-8")
        report = json.loads(self.scan("sample.txt"))
        self.assertEqual(report, {"codepoints": [f"U+{cp:X}" for cp in limits],
                                  "placeholder_count": 1})

    def test_only_explicit_inputs_and_no_words_in_output(self):
        table = self.root / "私有测试.tsv"
        table.write_text(HEADER + '1\t𠀃\t私有测试𠀁□\t𠀂\t"𠀄\t□"\n', encoding="utf-8-sig")
        original = table.read_bytes()
        (self.root / "more.txt").write_text("𠀀𠀃〇", encoding="utf-8")
        (self.root / "unlisted.txt").write_text("𠀅", encoding="utf-8")
        args = (str(table), "more.txt")
        codes = ["U+20000", "U+20001", "U+20002", "U+20003", "U+20004"]
        self.assertEqual(json.loads(self.scan(*args)), {"codepoints": codes, "placeholder_count": 2})
        self.assertEqual(self.scan("--unicodes", *args), "\n".join(codes) + "\n")
        self.assertEqual(table.read_bytes(), original)

    def test_utf16_tables_match_both_package_byte_orders(self):
        table = self.root / "words.tsv"
        for encoding in ("utf-16-le", "utf-16-be"):
            table.write_bytes(("\ufeff" + HEADER + "1\t甲\t𠀀\ta\t□\n").encode(encoding))
            self.assertEqual(json.loads(self.scan(table)),
                             {"codepoints": ["U+20000"], "placeholder_count": 1})

    def test_empty_subset_needs_no_font(self):
        table = ROOT / "packages/examples/synthetic-legacy-v1/words.tsv"
        self.assertEqual(self.scan("--unicodes", str(table)), "")
        self.assertEqual(json.loads(self.scan(str(table))), {"codepoints": [], "placeholder_count": 0})

    def test_failed_input_never_prints_partial_results_or_path(self):
        (self.root / "valid.txt").write_text("𠀀", encoding="utf-8")
        for suffix, data in [(".txt", b"\xff"), (".txt", b"\x00"), (".zip", b"not text"),
                             (".tsv", b"wrong header"), (".tsv", (HEADER + "私有测试\n").encode())]:
            with self.subTest(suffix=suffix, size=len(data)):
                bad = self.root / ("私有测试" + suffix)
                bad.write_bytes(data)
                self.scan("valid.txt", str(bad), status=2)
        self.scan(str(self.root / "私有测试-missing.txt"), status=2)
        link = self.root / "私有测试-link.txt"
        link.symlink_to(self.root / "valid.txt")
        self.scan(str(link), status=2)
        self.scan(str(self.root), status=2)
        self.scan(status=2)


if __name__ == "__main__":
    unittest.main()
