#!/usr/bin/env python3
"""Prepare two pinned public Tizen SRPM source trees outside the knowledge store."""

import argparse
import gzip
import hashlib
import io
import re
import shutil
import struct
import subprocess
import tarfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import urlopen

SNAPSHOT = "tizen-10.1-unified_20261224.062407"
BASE = (
    "https://download.tizen.org/snapshots/TIZEN/Tizen-10.1/"
    f"Tizen-10.1-Unified/{SNAPSHOT}/repos/standard/source/"
)
# Package size and SHA-256 from this snapshot's primary.xml.gz (docs/tizen-sources.md).
PACKAGES = {
    "gstreamer": (
        "1.24.11-40",
        44725705,
        "3c467f313fa23f292a3ea016e4b5d9b1cc3da9d3a03facdfcc628ce41c08898d",
    ),
    "gst-plugins-tizen": (
        "1.24.11-69",
        677589,
        "5179e317830e4dbd606ab8835b59ff0e3014a362bdbc627af1b35432f6d3396a",
    ),
}


def checked_payload(cache, package, offline):
    version, size, digest = PACKAGES[package]
    rpm = cache / f"{package}-{version}.src.rpm"
    if rpm.is_symlink() or (rpm.exists() and not rpm.is_file()):
        raise ValueError(f"Expected a regular file: {rpm}")
    if rpm.exists():
        with rpm.open("rb") as src:
            data = src.read(size + 1)
    else:
        if offline:
            raise FileNotFoundError(rpm)
        print("GET", BASE + rpm.name, flush=True)
        with urlopen(BASE + rpm.name, timeout=60) as src:
            data = src.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"SRPM size or SHA-256 mismatch: {rpm}")
    if not rpm.exists():
        with rpm.open("xb") as out:
            out.write(data)
    print(rpm.name, digest, flush=True)
    return data


def unpack_srpm(data, dest):
    """Read the lead, signature and header of these exact RPMs, then gzip/newc."""
    offset = 96
    for signature in (True, False):
        if data[offset : offset + 3] != bytes.fromhex("8eade8"):
            raise ValueError("Unexpected RPM header")
        entries, length = struct.unpack_from(">II", data, offset + 8)
        offset += 16 + 16 * entries + length
        if signature:
            offset = (offset + 7) & ~7
    with gzip.GzipFile(fileobj=io.BytesIO(data[offset:])) as src:
        archive = src.read(50_000_000)
    pos = 0
    while archive[pos : pos + 6] == b"070701":
        size = int(archive[pos + 54 : pos + 62], 16)
        length = int(archive[pos + 94 : pos + 102], 16)
        pos += 110
        name = archive[pos : pos + length - 1].decode("ascii")
        if name == "TRAILER!!!":
            return
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
            raise ValueError(f"Unexpected SRPM member: {name}")
        pos = (pos + length + 3) & ~3
        with (dest / name).open("xb") as out:
            out.write(archive[pos : pos + size])
        pos = (pos + size + 3) & ~3
    raise ValueError("Incomplete SRPM archive")


def prepare(data, package, tree, *, patch_count=None, scratch=None):
    srpm = (tree if scratch is None else scratch) / "srpm"
    srpm.mkdir(parents=True)
    unpack_srpm(data, srpm)
    prefix = package + "-" + PACKAGES[package][0].split("-")[0]
    tarball = srpm / (prefix + ".tar.gz")
    with tarfile.open(tarball, "r|gz") as archive:
        for entry in archive:
            if entry.isdir():
                continue
            path = PurePosixPath(entry.name).relative_to(prefix)
            if ".." in path.parts or "\\" in entry.name or path.parts[0] == "srpm":
                raise ValueError(f"Unexpected tar entry: {entry.name}")
            dest = tree.joinpath(*path.parts)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not entry.isfile():
                # This single relative link is deleted by Tizen's first patch.
                if (
                    entry.issym()
                    and path.as_posix()
                    == "subprojects/gst-devtools/docs/fakesrc.simple.validatetest.ini"
                    and entry.linkname == "fakesrc.simple.validatetest"
                ):
                    dest.symlink_to(entry.linkname)
                    continue
                raise ValueError(f"Unexpected tar member: {entry.name}")
            with archive.extractfile(entry) as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)
    tarball.unlink()  # redundant copy in this fresh temporary tree
    spec = (srpm / f"{package}.spec").read_text(encoding="utf-8")
    version, release = PACKAGES[package][0].split("-")
    for field, value in (("Version", version), ("Release", release)):
        if not re.search(rf"^{field}:\s+{re.escape(value)}$", spec, re.MULTILINE):
            raise ValueError(f"{package}: unexpected {field}")
    patches = dict(re.findall(r"^Patch(\d+):\s+(\S+)", spec, re.MULTILINE))
    order = re.findall(r"^%patch(\d+) -p1$", spec, re.MULTILINE)
    expected = [str(i) for i in range(28)] if package == "gstreamer" else []
    if order != expected or set(order) != set(patches):
        raise ValueError("Unexpected patch list")
    if patch_count is not None:
        if not 0 <= patch_count <= len(order):
            raise ValueError("Patch count outside the release")
        order = order[:patch_count]
    for number in order:
        path = srpm / patches[number]
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rb") as src:
            subprocess.run(
                ["patch", "--forward", "--silent", "--fuzz=0", "-p1"],
                cwd=tree,
                input=src.read(),
                check=True,
            )
    print(f"{package}: {len(order)} patches applied", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="a separate directory outside the repository")
    parser.add_argument("--offline", action="store_true", help="use only DIRECTORY/cache")
    args = parser.parse_args()
    root = args.directory.resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[1]):
        parser.error("Choose a directory outside the repository.")
    if not shutil.which("patch"):
        parser.error("GNU patch is required.")
    for name in PACKAGES:
        if (root / name).exists() or (root / name).is_symlink():
            parser.error(f"Refusing to overwrite {root / name}")
    cache = root / "cache"
    if cache.is_symlink():
        parser.error(f"Refusing symlink {cache}")
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as tmp:
        for name in PACKAGES:
            prepare(checked_payload(cache, name, args.offline), name, Path(tmp) / name)
        for name in PACKAGES:
            (Path(tmp) / name).rename(root / name)
            print(root / name)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Tizen source preparation failed: {exc}") from exc
