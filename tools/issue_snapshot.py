"""Prepare three pre-change files for a separate evaluation process. No network or in-place edits."""

import argparse
import hashlib
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from .fetch_tizen import PACKAGES, unpack_srpm
else:
    from fetch_tizen import PACKAGES, unpack_srpm

# The postimages were exported with all 28 patches by tools/fetch_tizen.py.
FILES = {
    "subprojects/gst-plugins-bad/ext/webrtc/gstwebrtcbin.c": "2980be0cce0d351604ffe456422746c7082002246af1c91dcbcdfc360112c652",
    "subprojects/gst-plugins-base/gst-libs/gst/sdp/gstsdpmessage.c": "43ba8bad95d63217381d3e5c4a923ec85cb0829955574b1b3def67427a51adb7",
    "subprojects/gst-plugins-base/gst-libs/gst/sdp/gstsdpmessage.h": "23af5913d7bd3a63b0763665888c9ae4c3b7e66a7203efd19bad621a0b527403",
}


def checked(path, digest, limit=2_000_000):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f"Invalid input file {path.name}")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"Unexpected SHA-256 for {path.name}")
    return raw


def load_patches(root, private):
    version, size, pin = PACKAGES["gstreamer"]
    rpm = checked(root / "cache" / f"gstreamer-{version}.src.rpm", pin, size)
    unpack_srpm(rpm, private)
    export = root / "gstreamer/srpm"

    def member(name):
        data = (private / name).read_bytes()
        return checked(export / name, hashlib.sha256(data).hexdigest(), len(data))

    spec = member("gstreamer.spec").decode("utf-8")
    order = re.findall(r"^%patch(\d+) -p1$", spec, re.MULTILINE)
    declarations = re.findall(r"^Patch(\d+):\s+(\S+)$", spec, re.MULTILINE)
    if order != [str(n) for n in range(28)] or order != [n for n, _ in declarations]:
        raise ValueError("Unexpected SRPM patch sequence")
    patches = []
    for n, name in declarations:
        raw = member(name)
        if int(n) <= 20:
            continue
        blocks = []
        for chunk in re.split(rb"(?m)(?=^diff --git )", raw):
            header = chunk.split(b"\n", 1)[0]
            for rel in FILES:
                if header == f"diff --git a/{rel} b/{rel}".encode():
                    blocks.append(chunk)
        if len(blocks) != (2 if n == "21" else 1):
            raise ValueError(f"Unexpected targets in Patch{n}")
        patches.append(b"".join(blocks))
    return patches


def apply(work, patches, reverse):
    direction = "--reverse" if reverse else "--forward"
    for block in patches:
        subprocess.run(
            ["patch", direction, "--batch", "--silent", "--fuzz=0", "-p1"],
            cwd=work,
            input=block,
            check=True,
            timeout=15,
        )


def snapshot(root: Path, out: Path):
    root = root.resolve(strict=True)
    if out.exists() or out.is_symlink() or out.resolve().is_relative_to(root):
        raise ValueError("A new output directory outside the input is required")
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory() as tmp:
        private = Path(tmp)
        patches = load_patches(root, private)
        work = private / "work"
        for rel, pin in FILES.items():
            dst = work / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(checked(root / "gstreamer" / rel, pin))
        apply(work, reversed(patches), True)
        previous = {Path(rel).name: (work / rel).read_bytes() for rel in FILES}
        apply(work, patches, False)
        for rel, pin in FILES.items():
            checked(work / rel, pin)
    out.mkdir(mode=0o700)
    for name, raw in previous.items():
        with (out / name).open("xb") as file:
            file.write(raw)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    snapshot(args.root, args.out)
