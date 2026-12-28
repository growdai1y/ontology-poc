#!/usr/bin/env python3
"""List pinned Tizen Unified source RPMs, not packages installed on a TV."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen
from xml.etree import ElementTree

if __package__:
    from .fetch_tizen import BASE, PACKAGES
else:
    from fetch_tizen import BASE, PACKAGES

SHA256 = "9e101890a36d700fd4cc2cc82c97bc3fb8d718e3430f7150531189a0ac9e5f2f"
SIZE = 266133
NS = {"c": "http://linux.duke.edu/metadata/common", "rpm": "http://linux.duke.edu/metadata/rpm"}


def metadata(cache, offline):
    path = cache / f"{SHA256}-primary.xml.gz"
    if cache.is_symlink() or path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Use a regular file in a local cache directory")
    if path.exists():
        with path.open("rb") as src:
            raw = src.read(SIZE + 1)
    else:
        if offline:
            raise FileNotFoundError(path)
        with urlopen(BASE + "repodata/" + path.name, timeout=30) as src:
            raw = src.read(SIZE + 1)
    if len(raw) != SIZE or hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("primary.xml.gz size or SHA-256 mismatch")
    if not path.exists():
        cache.mkdir(exist_ok=True)
        with path.open("xb") as out:
            out.write(raw)
    return ElementTree.fromstring(gzip.decompress(raw))


def inventory(root):
    rows = {}
    for pkg in root.findall("c:package", NS):
        name = pkg.findtext("c:name", namespaces=NS)
        if not name or name in rows or pkg.findtext("c:arch", namespaces=NS) != "src":
            raise ValueError(f"Duplicate or unexpected source package: {name}")
        v = pkg.find("c:version", NS).attrib
        version = f"{v['ver']}-{v['rel']}"
        if v.get("epoch", "0") != "0":
            version = v["epoch"] + ":" + version
        if name in PACKAGES:
            expected, _, checksum = PACKAGES[name]
            if version != expected or pkg.findtext("c:checksum", namespaces=NS) != checksum:
                raise ValueError(f"Unexpected version or checksum: {name}")
        # Retain capability names verbatim. No inferred runtime or package links.
        requires = pkg.findall("c:format/rpm:requires/rpm:entry", NS)
        deps = sorted({item.attrib["name"] for item in requires})
        rows[name] = {"name": name, "version": version, "depends": deps}
    if len(rows) != int(root.attrib["packages"]) or not PACKAGES.keys() <= rows.keys():
        raise ValueError("Incomplete source inventory")
    return {"packages": list(rows.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--offline", action="store_true", help="use only DIRECTORY/cache")
    args = parser.parse_args()
    root = args.directory.resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("Choose a directory outside the repository.")
    target = root / "inventory.json"
    if target.exists() or target.is_symlink():
        parser.error(f"Refusing to overwrite {target}")
    root.mkdir(parents=True, exist_ok=True)
    result = inventory(metadata(root / "cache", args.offline))
    with target.open("x", encoding="utf-8") as out:
        json.dump(result, out, indent=2, ensure_ascii=False)
        out.write("\n")
    print(f"{len(result['packages'])} source packages (not a TV image): {target}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ElementTree.ParseError) as exc:
        raise SystemExit(f"Tizen source inventory failed: {exc}") from exc
