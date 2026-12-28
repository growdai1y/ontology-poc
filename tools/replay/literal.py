"""Simple source-text baseline from the unmodified bus query and matching event locations."""

import argparse
from pathlib import Path
import csv

from .export import table


def search(source, window):
    q = (window / "symptom.txt").read_text().strip()
    if not q:
        raise ValueError("empty symptom")
    with (window / "events.tsv").open() as f:
        events = [e for e in csv.DictReader(f, delimiter="\t") if q in e["text"]]
    for p in sorted(source.rglob("*.c")):
        if p.is_symlink() or not p.is_file():
            continue
        file = p.relative_to(source).as_posix()
        for i, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
            if q in line:
                yield (
                    file,
                    i,
                    ",".join(e["id"] for e in events if e["file"] == file and e["line"] == str(i))
                    or "-",
                )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for k in ["source", "window", "output"]:
        p.add_argument(k, type=Path)
    a = p.parse_args()
    table(a.output, ["file", "line", "event"], search(a.source, a.window))
