"""Isolated evaluation after the proposals have been recorded."""

from pathlib import Path
import argparse
import hashlib
import subprocess
from tempfile import TemporaryDirectory

from .record import headers
from .export import read, write, digest


def check(lab, first, controls):
    with TemporaryDirectory() as d:
        root = Path(d)
        exe = root / "check"
        inc = lab / "deps/usr"
        subprocess.run(
            [
                "cc",
                str(Path(__file__).with_name("check.c")),
                *headers(inc),
                "-l:libgstbase-1.0.so.0",
                "-l:libgstreamer-1.0.so.0",
                "-l:libglib-2.0.so.0",
                "-o",
                str(exe),
            ],
            check=True,
        )
        env = dict(
            HOME=d,
            PATH="/usr/bin:/bin",
            LC_ALL="C",
            GST_REGISTRY_1_0=str(root / "r.bin"),
            GST_PLUGIN_SYSTEM_PATH_1_0=str(lab / "plugins"),
            GST_PLUGIN_PATH_1_0="",
        )
        output = []
        baseline = read(first / "record.json")

        def kept(row):
            return {r["path"]: r["sha256"] for r in row["requests"] if r["path"] != "/b.bin"}

        for name, body in [
            ("initial", b"WEBVTT"),
            ("newline", b"WEBVTT\n"),
            ("letter", b"WEBVTTX"),
            ("repeat", b"WEBVTT"),
            ("other", b"123456"),
        ]:
            source = first if name == "initial" else controls.parent / (controls.name + "-" + name)
            row = read(source / "record.json")
            if (
                row["raw_sha256"] != digest(source / "raw.tsv")
                or row["loaded"] != baseline["loaded"]
                or row["runtime"] != baseline["runtime"]
                or (name != "other" and kept(row) != kept(baseline))
            ):
                raise ValueError("capture or controls changed")
            target = "/a.bin" if name == "other" else "/b.bin"
            key = hashlib.sha256(body).hexdigest()
            match = [r for r in row["requests"] if r["path"] == target]
            if len(match) != 1 or match[0]["sha256"] != key:
                raise ValueError("response mismatch")
            raw = subprocess.run(
                [str(exe)], env=env, input=body, stdout=subprocess.PIPE, check=True, timeout=20
            ).stdout
            result, path = raw.decode().splitlines()
            caps, probability = result.split("\t")
            if digest(Path(path)) != row["loaded"]["libgsttypefindfunctions.so"]:
                raise ValueError("wrong plugin")
            output.append(
                dict(variant=name, hex=body.hex(), caps=caps, probability=int(probability), capture=row)
            )
        return output


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ["lab", "first", "prefix", "output"]:
        p.add_argument(k, type=Path)
    a = p.parse_args()
    results = check(a.lab.resolve(), a.first, a.prefix)
    write(a.output, results)
    for r in results:
        print(r["variant"], r["caps"], r["probability"], r["capture"]["status"], r["capture"]["frames"])
