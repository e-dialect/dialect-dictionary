"""Inventory local Docker-save archives without loading images or unpacking layer paths.

Expected input is a trusted local candidate tar.gz with uncompressed layers. Reject other formats instead of
hashing a compressed blob as the uncompressed diff ID. Paths are image-relative.
A filename is evidence of a candidate notice, never proof of a license grant.
"""
import argparse
from collections import Counter
import csv
from email.parser import BytesParser
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import tarfile
import tempfile

if __package__:
    from .image_bundle import check_bundle
else:
    from image_bundle import check_bundle

PREFIX = "dialect-dictionary/images/"
SITES = tuple(f"usr/local/lib/python{v}/site-packages/" for v in ("3.10", "3.12"))
WEB = "usr/share/nginx/html/"
DPKG = "var/lib/dpkg/status"
APK = "lib/apk/db/installed"
DOC = re.compile(r"^(licen[sc]es?|copyright|copying|notice|authors|patents)([._-].*)?$", re.I)
FONT = re.compile(r"\.(ttf|otf|woff2?|eot|ttc)$", re.I)


def _write(path, obj):
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, sort_keys=True, indent=1)
        f.write("\n")


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _copy_archives(bundle, dest):
    expected = {"backend.tar", "website.tar", "images.json"}
    with tarfile.open(bundle, "r|gz") as src:
        for entry in src:
            if not entry.name.startswith(PREFIX):
                continue
            name = entry.name[len(PREFIX):]
            _require(entry.isfile() and name in expected, "Unexpected or duplicate image archive")
            _require(entry.size <= (1048576 if name.endswith(".json") else 2**30), "Oversized image archive")
            expected.remove(name)
            with (dest / name).open("xb") as target:
                shutil.copyfileobj(src.extractfile(entry), target, 1024 * 1024)
    _require(not expected, "Missing images.json or image tar")
    return check_bundle(dest)


def _digest(stream, keep=False):
    h = hashlib.sha256()
    payload = bytearray()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(block)
        if keep:
            _require(len(payload) + len(block) <= 16 * 1024 * 1024, "Oversized package metadata")
            payload.extend(block)
        elif not payload:
            payload.extend(block[:4])
    return h.hexdigest(), bytes(payload)


def _metadata(name):
    return (name in (DPKG, APK) or
            name.startswith("var/lib/dpkg/info/") and name.endswith(".list") or
            name.startswith(SITES) and name.endswith((".dist-info/METADATA", ".dist-info/RECORD")))


def _document(path):
    # Exclude program modules under packaging/licenses and unrelated notice.html templates.
    if path.lower().endswith((".py", ".pyc", ".js", ".css", ".html")):
        return False
    return bool(DOC.fullmatch(posixpath.basename(path)) or path.startswith("usr/share/common-licenses/")
                or "/licenses/" in path)


def _overlay(fs, layer, number, ledger, documents, web_content=None):
    """Whiteouts affect only lower layers, regardless of the order in the tar."""
    additions = {}
    masks = []
    for member in layer:
        name = member.name
        if name == "." and member.isdir():
            continue
        path = PurePosixPath(name)
        _require(not path.is_absolute() and ".." not in path.parts and str(path) == name
                 and name not in additions, "Unexpected or duplicate layer path")
        row = {"layer": number, "bytes": member.size}
        if path.name.startswith(".wh."):
            _require(member.isfile() and not member.size, "Invalid OCI whiteout")
            opaque = path.name == ".wh..wh..opq"
            target = path.parent if opaque else path.with_name(path.name[4:])
            masks.append((target.as_posix() if target.parts else "", opaque))
            row["type"] = "opaque" if opaque else "whiteout"
        elif member.isfile():
            row["type"] = "file"
            document = _document(name)
            asset = (web_content is not None and name.startswith(WEB)
                     and name.lower().endswith((".js", ".css", ".html", ".svg", ".png")))
            sha, data = _digest(layer.extractfile(member), _metadata(name) or document or asset)
            if asset:
                target = web_content / sha
                if not target.exists():
                    with target.open("xb") as f:
                        f.write(data)
            if document:
                row["document"] = True
                target = documents / sha
                if not target.exists():
                    with target.open("xb") as f:
                        f.write(data)
            row["sha256"] = sha
            if _metadata(name):
                row["_data"] = data
            if data.startswith(b"\x7fELF"):
                row["elf"] = True
        elif member.isdir():
            row["type"] = "directory"
        elif member.islnk() or member.issym():
            row.update(type="hardlink" if member.islnk() else "symlink", target=member.linkname)
        else:
            raise ValueError("Unsupported device or special file in layer")
        additions[name] = row

    hidden = 0
    for target, opaque in masks:
        prefix = target + "/" if target else ""
        remove = [key for key in fs if key.startswith(prefix) or (not opaque and key == target)]
        hidden += len(remove)
        for key in remove:
            del fs[key]
    for name, row in additions.items():
        kind = row["type"]
        if kind == "hardlink":
            source = fs.get(row["target"])
            _require(source and "sha256" in source, "Unresolved image hardlink")
            target = row["target"]
            row.update(source)
            row.update(type=kind, layer=number, target=target)
            if _document(name):
                _require((documents / row["sha256"]).is_file(), "Unpreserved hardlinked notice")
                row["document"] = True
        if kind not in {"opaque", "whiteout"}:
            if kind != "directory" and fs.get(name, {}).get("type") == "directory":
                for key in [k for k in fs if k.startswith(name + "/")]:
                    del fs[key]
                    hidden += 1
            fs[name] = row
        ledger.write(json.dumps(dict(path=name, **_public(row)), ensure_ascii=False) + "\n")
    return {"entries": len(additions), "whiteouts": len(masks), "hidden_entries": hidden}


def _public(row):
    return {k: v for k, v in row.items() if not k.startswith("_")}


def _packages(fs, env):
    """Join package manager ownership records and license-file candidates."""
    docs = {p for p, v in fs.items() if v.get("document")}
    packages, owners = [], {}

    def add(manager, name, version, metadata, declaration, candidates, paths, source=None):
        _require(name and version, "Missing package name or version")
        files = sorted(docs.intersection(candidates))
        if files:
            evidence = "document_candidate"
        elif declaration:
            evidence = "metadata_only"
        else:
            evidence = "unknown"
        item = dict(manager=manager, name=name, version=version, metadata=metadata,
                    declaration=declaration, documents=files, evidence=evidence)
        if source is not None:
            # Installed metadata is a locator, not verified source or a license grant.
            item["source"] = source
        packages.append(item)
        for path in paths:
            owner = f"{manager}:{name}@{version}"
            owners[path] = owner
            # Debian merged-/usr: package lists can still use /bin and /lib.
            head, _, tail = path.partition("/")
            link = fs.get(head, {})
            if tail and link.get("type") == "symlink" and link.get("target") == "usr/" + head:
                owners["usr/" + path] = owner

    if DPKG in fs:
        for block in fs[DPKG]["_data"].decode().strip().split("\n\n"):
            meta = BytesParser().parsebytes(block.encode(), headersonly=True)
            if meta.get("Status") != "install ok installed":
                continue
            name = meta["Package"]
            lists = [f"var/lib/dpkg/info/{name}{suffix}.list" for suffix in ("", ":" + meta["Architecture"])]
            paths = {line.lstrip("/") for f in lists if f in fs
                     for line in fs[f]["_data"].decode().splitlines()}
            folder = "usr/share/doc/" + name
            link = fs.get(folder, {})
            if link.get("type") == "symlink":
                folder = posixpath.normpath(posixpath.join("usr/share/doc", link["target"])).lstrip("/")
            # The binary version may include a rebuild suffix absent from Source.
            source = re.fullmatch(r"([a-z0-9+.-]+)(?:\s+\(([^()\s]+)\))?", meta.get("Source", name))
            _require(source, "Invalid Debian source reference")
            add("deb", name, meta["Version"], DPKG, None, paths | {folder + "/copyright"}, paths,
                dict(origin=source[1], version=source[2] or meta["Version"], architecture=meta["Architecture"]))
    if APK in fs:
        for block in fs[APK]["_data"].decode().strip().split("\n\n"):
            fields, paths, directory = {}, set(), ""
            for line in block.splitlines():
                tag, _, value = line.partition(":")
                if tag == "F":
                    directory = value
                elif tag == "R":
                    paths.add(posixpath.join(directory, value))
                elif tag in ("P", "L", "V", "A", "o", "c"):
                    fields[tag] = value
            revision = fields.get("c", "")
            add("apk", fields["P"], fields["V"], APK, fields.get("L"), paths, paths,
                dict(origin=fields.get("o") or None, version=fields["V"], architecture=fields.get("A"),
                     revision=revision if re.fullmatch("[0-9a-f]{40}", revision) else None))
    version = env.get("PYTHON_VERSION", "")
    binary = "python" + ".".join(version.split(".")[:2])
    if version and f"usr/local/bin/{binary}" in fs:
        add("image_env", "CPython", env["PYTHON_VERSION"], "config.Env.PYTHON_VERSION", None,
            [f"usr/local/lib/{binary}/LICENSE.txt"],
            [f"usr/local/bin/{binary}", f"usr/local/lib/lib{binary}.so.1.0"])

    for name, row in fs.items():
        if not name.startswith(SITES) or not name.endswith(".dist-info/METADATA"):
            continue
        meta = BytesParser().parsebytes(row["_data"], headersonly=True)
        folder = posixpath.dirname(name)
        record = fs.get(folder + "/RECORD", {}).get("_data", b"")
        base = posixpath.dirname(folder) + "/"
        paths = {posixpath.normpath(base + line[0]) for line in csv.reader(io.StringIO(record.decode())) if line}
        paths.update(f for f in docs if f.startswith(folder + "/"))
        declaration = meta.get("License-Expression") or meta.get("License")
        if not declaration or declaration.strip().upper() == "UNKNOWN":
            declaration = [x for x in meta.get_all("Classifier", []) if x.startswith("License :: ")] or None
        manager = "pip" if base in SITES else "pip-vendored"
        add(manager, meta["Name"], meta["Version"], name, declaration,
            [p for p in paths if p.startswith(folder + "/")], paths)
        packages[-1]["declared_license_files"] = meta.get_all("License-File", [])
    return packages, owners, sorted(docs)


def _scan(path, service, expected, out):
    fs, layers, blobs = {}, [], {}
    history, last = [], {}
    web_content = out / "web-content" if service == "website" else None
    if web_content is not None:
        web_content.mkdir()
    with tarfile.open(path, "r:") as archive, (out / (service + "-layers.jsonl")).open("x", encoding="utf-8") as log:
        items = json.load(archive.extractfile("manifest.json"))
        _require(len(items) == 1, "Expected one image per tar")
        item = items[0]
        config = json.load(archive.extractfile(item["Config"]))
        env = dict(line.split("=", 1) for line in config["config"]["Env"] if "=" in line)
        diffs = config["rootfs"]["diff_ids"]
        _require(len(diffs) == len(item["Layers"]) > 0, "Unexpected number of diff IDs")
        for m in archive:
            if not m.isfile():
                _require(m.isdir(), "Unexpected image archive member")
                continue
            sha, _ = _digest(archive.extractfile(m))
            if m.name.startswith("blobs/"):
                _require(m.name == "blobs/sha256/" + sha, "OCI blob checksum mismatch")
            blobs[m.name] = {"bytes": m.size, "sha256": sha}
        for n, name in enumerate(item["Layers"]):
            blob = blobs[name]
            _require("sha256:" + blob["sha256"] == diffs[n],
                     "Layer diff ID mismatch or unsupported compressed layer")
            with tarfile.open(fileobj=archive.extractfile(name), mode="r:") as t:
                stats = _overlay(fs, t, n, log, out / "documents", web_content)
            layers.append(dict(index=n, blob=name, diff_id=diffs[n], **blob, **stats))
            # Preserve earlier package versions even if a later whiteout replaces their metadata.
            current = {p: v.get("sha256") for p, v in fs.items()
                       if p in (APK, DPKG) or p.endswith(".dist-info/METADATA")}
            if current != last:
                snapshot, _, _ = _packages(fs, env)
                history.append({"layer": n, "packages": snapshot})
                last = current
    _write(out / f"{service}-package-history.json", history)
    packages, owners, docs = _packages(fs, env)
    _require(packages and (DPKG if service == "backend" else APK) in fs, "Missing package database")
    if service == "backend":
        prefixes = [prefix for prefix in SITES if any(p.startswith(prefix) for p in fs)]
        _require(len(prefixes) == 1, "Missing or mixed Python environments")
        prefix = prefixes[0]
        site = {p[len(prefix):]: v["sha256"] for p, v in fs.items() if p.startswith(prefix) and "sha256" in v}
        records = {p[len(prefix):]: v["_data"].decode() for p, v in fs.items()
                   if p.startswith(prefix) and p.endswith(".dist-info/RECORD")}
        _require(site and records and "usr/bin/ffmpeg" in fs, "Backend runtime incomplete")
        _write(out / "backend-site-packages.json", site)
        _write(out / "backend-records.json", records)
    else:
        static = {p[len(WEB):]: v["sha256"] for p, v in fs.items() if p.startswith(WEB) and "sha256" in v}
        _require({"index.html", "mobile/index.html"} <= static.keys(), "Website runtime incomplete")
        _write(out / "website-static.json", static)

    def assets(paths):
        return {p: dict(_public(fs[p]), owner=owners.get(p)) for p in paths}

    binaries = assets(p for p, v in fs.items() if v.get("elf") or p == "usr/local/bin/gunicorn")
    fonts = assets(p for p, v in fs.items() if FONT.search(p) and "sha256" in v)
    for suffix, value in (("files", {p: _public(v) for p, v in fs.items()}), ("blobs", blobs),
                          ("packages", packages), ("documents", assets(docs)), ("fonts", fonts),
                          ("binaries", binaries)):
        _write(out / f"{service}-{suffix}.json", value)
    return {"service": service, "archive": expected["archives"][service],
            "revision": (config["config"].get("Labels") or {}).get("org.opencontainers.image.revision"),
            "id": expected["images"][service]["id"], "config": item["Config"],
            "platform": expected["images"][service]["platform"], "layers": layers,
            "files": len(fs), "binaries": len(binaries), "fonts": len(fonts), "documents": len(docs),
            "unattributed_binaries": sum(not b["owner"] for b in binaries.values()),
            "packages": dict(Counter(p["manager"] for p in packages)),
            "license_evidence": dict(Counter(p["evidence"] for p in packages))}


def scan_images(bundle: Path, out: Path) -> dict:
    """Scan local Docker-save members only. Caller removes web-content after asset checks."""
    out.mkdir(parents=True, exist_ok=True)
    _require(not out.is_symlink() and not any(out.iterdir()), "Image output must be a new empty directory")
    try:
        (out / "documents").mkdir()
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            root = Path(tmp)
            record = _copy_archives(bundle, root)
            images = [_scan(root / f"{s}.tar", s, record, out) for s in ("backend", "website")]
    except (tarfile.TarError, KeyError, TypeError, AttributeError, EOFError, UnicodeError) as exc:
        raise ValueError("Invalid or incomplete image archive") from exc
    blockers = []
    if not images[0]["revision"] or images[0]["revision"] != images[1]["revision"]:
        blockers.append("两镜像 revision 标签缺失或不同，须核对构建输入和来源版本。")
    for image in images:
        name, evidence = image["service"], image["license_evidence"]
        missing = evidence.get("metadata_only", 0) + evidence.get("unknown", 0)
        if missing:
            blockers.append(f"{name}: {missing} 个安装组件未匹配到独立许可资料候选，须逐项补证。")
        blockers.append(f"{name}: 当前包中声明的适用性、历史镜像层和对应源码交付均未逐项核准。")
    result = {"images": images, "blockers": blockers, "static_file": "website-static.json"}
    _write(out / "image-summary.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="离线核对本地候选包的双镜像清单。成功仅表示完成扫描，发布仍受阻。")
    parser.add_argument("bundle", type=Path, help="可信本地候选包 tar.gz，内含未压缩镜像层")
    parser.add_argument("out", type=Path, help="新建的私有清单目录，含声明和静态文件副本，请勿公开")
    args = parser.parse_args()
    try:
        args.out.mkdir(mode=0o700, parents=True)
        scan_images(args.bundle, args.out)
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(f"扫描失败，请检查输入包并使用新的输出目录。{exc}")
    print(f"清单已生成，发布仍为 BLOCKED。详见 {args.out / 'image-summary.json'}")
