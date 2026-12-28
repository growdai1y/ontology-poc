"""Isolate the four files immediately before/after Patch11 of Tizen GStreamer 1.24.11-40."""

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

GOOD = "subprojects/gst-plugins-good/"
HLS = GOOD + "ext/adaptivedemux2/hls/"
STREAM = HLS + "gsthlsdemux-stream.c"
MESON = GOOD + "meson.build"
# SHA-256 of the four complete postimages exported by tools/fetch_tizen.py.
FILES = {
    STREAM: "c35521e7da3f534b158b80e95dcfbdcbad91b07da6b43b52b6f784d61b428a3d",
    HLS + "gsthlsdemux-util.c": "9cb740898a8665ba80c9080e38ad221ffb1905ca63dd8b3fae52155327efa96f",
    "subprojects/gst-plugins-base/gst/typefind/gsttypefindfunctions.c": "ac3850c2f9ec6b996298f76991dca4e035d48824e040042922c2eb49951418b0",
    MESON: "e4b03462cd2d6ca37df86d5ca9a5cdfbdb2daea5e295f0ac9cfab112657fa5e0",
}
EXPECTED = {11: [STREAM, MESON], 13: [MESON], 16: [STREAM, MESON], 17: [MESON]}


def _read(path, digest, limit=2_000_000):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f"Invalid input file {path.name}")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError(f"Unexpected SHA-256 for {path.name}")
    return raw


def _patches(root, private):
    version, size, pin = PACKAGES["gstreamer"]
    rpm = _read(root / "cache" / f"gstreamer-{version}.src.rpm", pin, size)
    unpack_srpm(rpm, private)

    def member(name):
        data = (private / name).read_bytes()
        return _read(root / "gstreamer/srpm" / name, hashlib.sha256(data).hexdigest(), len(data))

    spec = member("gstreamer.spec").decode("utf-8")
    order = re.findall(r"^%patch(\d+) -p1$", spec, re.MULTILINE)
    declarations = re.findall(r"^Patch(\d+):\s+(\S+)$", spec, re.MULTILINE)
    if order != [str(n) for n in range(28)] or order != [n for n, _ in declarations]:
        raise ValueError("Unexpected SRPM patch sequence")
    result = {}
    for number, name in declarations:
        raw = member(name)
        n = int(number)
        if n < 11:
            continue
        blocks = {}
        for chunk in re.split(rb"(?m)(?=^diff --git )", raw):
            header = chunk.split(b"\n", 1)[0]
            for path in FILES:
                if header == f"diff --git a/{path} b/{path}".encode():
                    blocks[path] = chunk
        if list(blocks) != EXPECTED.get(n, []):
            raise ValueError(f"Unexpected files in Patch{n}")
        if blocks:
            result[n] = b"".join(blocks.values())
    return result


def _apply(work, block, reverse=False):
    direction = "--reverse" if reverse else "--forward"
    subprocess.run(
        ["patch", direction, "--batch", "--silent", "--fuzz=0", "-p1"],
        cwd=work,
        input=block,
        check=True,
        timeout=15,
    )


def _verify_index(patch, before, after):
    """The Git index prefixes in 0012 independently identify both ends of its two edits."""
    pairs = re.findall(rb"^index ([0-9a-f]+)\.\.([0-9a-f]+) 100644$", patch, re.MULTILINE)
    if len(pairs) != len(EXPECTED[11]):
        raise ValueError("Missing Patch11 blob IDs")
    for path, pair in zip(EXPECTED[11], pairs, strict=True):
        for stage, prefix in zip((before, after), pair, strict=True):
            data = stage[Path(path).name]
            blob = b"blob %d\0" % len(data) + data
            if not hashlib.sha1(blob, usedforsecurity=False).hexdigest().startswith(prefix.decode()):
                raise ValueError(f"Patch11 blob ID mismatch for {path}")


def snapshot(root: Path, out: Path):
    """Leave no diff, solution or source metadata in the isolated pre-change directory."""
    root = root.resolve(strict=True)
    if out.exists() or out.is_symlink() or out.resolve().is_relative_to(root):
        raise ValueError("A new output directory outside the input is required")
    with TemporaryDirectory() as tmp:
        private = Path(tmp)
        patches = _patches(root, private)
        work = private / "work"
        for path, digest in FILES.items():
            dst = work / path
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(_read(root / "gstreamer" / path, digest))

        def capture():
            return {Path(path).name: (work / path).read_bytes() for path in FILES}

        for n in reversed(patches):
            if n > 11:
                _apply(work, patches[n], reverse=True)
        after = capture()
        _apply(work, patches[11], reverse=True)
        before = capture()
        _verify_index(patches[11], before, after)
        _apply(work, patches[11])
        if capture() != after:
            raise ValueError("Patch11 round trip failed")
        for n in patches:
            if n > 11:
                _apply(work, patches[n])
        for path, digest in FILES.items():
            _read(work / path, digest)

    out.mkdir(mode=0o700, parents=True)
    for stage, files in (("before", before), ("after", after)):
        folder = out / stage
        folder.mkdir(mode=0o700)
        for name, data in files.items():
            with (folder / name).open("xb") as file:
                file.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    snapshot(args.root, args.out)
