"""Replay both fixed rankings from a captured input, check bytes, then run a separate query."""

from pathlib import Path
import argparse
import gzip
import subprocess
import sys
import shutil

from .export import read, table, digest, write
from .follow import investigate, stage

METHOD = Path(__file__).with_name("method")
DATA = METHOD.parents[2] / "docs/replay"


def repeat(out):
    out.mkdir(mode=0o700)
    for line in (METHOD / "SHA256SUMS").read_text().splitlines():
        expected, name = line.split()
        if digest(METHOD / name) != expected:
            raise ValueError(name)
    for name in ["02", "03", "01"]:
        folder = out / name
        folder.mkdir()
        src = DATA / name
        (folder / "INPUT.json").write_bytes(gzip.decompress((src / "INPUT.json.gz").read_bytes()))
        data = read(folder / "INPUT.json")
        shutil.copyfile(src / "transport.tsv", folder / "transport.tsv")
        (folder / "symptom.txt").write_text(data["symptom"] + "\n")
        for key in ("events", "sites", "links"):
            rows = data[key]
            table(folder / (key + ".tsv"), list(rows[0]), [r.values() for r in rows])
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(METHOD / "engine.py"),
                str(folder / "INPUT.json"),
                "--out",
                str(folder / "OUTPUT.json"),
            ],
            check=True,
            timeout=45,
        )
        if digest(folder / "OUTPUT.json") != digest(src / "OUTPUT.json"):
            raise ValueError("replay mismatch " + name)
        summary = investigate(folder)
        write(folder / "follow.json", summary)
        if summary != read(src / "follow.json"):
            raise ValueError("follow-up mismatch " + name)
        print(name, "OK", summary["source"], summary["status"], [p["events"] for p in summary["paths"]])
        if name != "01":
            print(stage(folder, out / "workspace", "gstreamer"))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    repeat(p.parse_args().output.resolve())
