"""Report CJK extension B–I code points in explicitly selected local text."""
import argparse
import csv
import io
import json
from pathlib import Path


# Unicode Blocks, not the host Python's version-dependent assigned characters.
# C, D, E, F, I are contiguous, as are G and H.
BLOCKS = ((0x20000, 0x2A6DF), (0x2A700, 0x2EE5F), (0x30000, 0x323AF))
HEADER = ["编号", "普通话", "方言", "发音", "注释"]


def fields(path):
    suffix = path.suffix.lower()
    if suffix not in (".tsv", ".txt") or path.is_symlink() or not path.is_file():
        raise ValueError("请选择本地 .txt 或 .tsv 普通文件")
    with path.open("rb") as raw:
        encoding = "utf-16" if raw.peek(2).startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        stream = io.TextIOWrapper(raw, encoding=encoding, newline="")
        if suffix == ".txt":
            yield from stream
            return
        rows = csv.reader(stream, delimiter="\t", strict=True)
        if next(rows, None) != HEADER:
            raise ValueError("需要 legacy-tsv-v1 五列表头")
        for row in rows:
            if len(row) != 5 or any("\n" in cell or "\r" in cell for cell in row):
                raise ValueError(f"第 {rows.line_num} 行应为五列且字段内不可换行")
            yield from row[1:]  # Skip the external ID.


def main():
    parser = argparse.ArgumentParser(description="扫描公开文本的扩展 B–I 汉字码位，单独统计缺字框 □。")
    parser.add_argument("files", nargs="+", type=Path, metavar="FILE",
                        help="纯文本 .txt 或 legacy-tsv-v1 词表 .tsv，UTF-8 或带 BOM 的 UTF-16")
    parser.add_argument("--unicodes", action="store_true",
                        help="仅输出去重的 U+ 码位，每行一个，供 pyftsubset --unicodes-file 使用")
    args = parser.parse_args()
    found = set()
    placeholders = 0
    for index, path in enumerate(args.files, 1):
        try:
            for text in fields(path):
                if "\x00" in text:
                    raise ValueError("检测到空字节，请使用 UTF-8 或带 BOM 的 UTF-16")
                placeholders += text.count("□")
                for cp in map(ord, text):
                    if cp >= 0x20000 and any(start <= cp <= end for start, end in BLOCKS):
                        found.add(cp)
        except (OSError, UnicodeError, csv.Error):
            parser.error(f"第 {index} 个输入无法读取，请检查文件权限、编码与分隔格式")
        except ValueError as exc:
            parser.error(f"第 {index} 个输入有误，{exc}")

    codes = [f"U+{cp:X}" for cp in sorted(found)]
    if args.unicodes:
        for code in codes:
            print(code)
    else:
        print(json.dumps({"codepoints": codes, "placeholder_count": placeholders}))


if __name__ == "__main__":
    main()
