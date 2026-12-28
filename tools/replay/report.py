"""Offline review page for the three recorded windows. Never imported by the ranker."""

import argparse
import json
from pathlib import Path
from .export import read, digest
from .repeat import DATA


def report(root, output):
    pages = {}
    for label, reviews in [("02", "trs"), ("03", "uv"), ("01", "pq")]:
        window = root / label
        if any(
            digest(window / f) != digest(DATA / label / f)
            for f in ("OUTPUT.json", "follow.json", "transport.tsv")
        ):
            raise ValueError("This report may only display the archived comparison.")
        if digest(window / "INPUT.json") != read(window / "OUTPUT.json")["input_sha256"]:
            raise ValueError("Input changed")
        items = read(window / "INPUT.json")
        path = read(window / "follow.json")
        scores = read(window / "OUTPUT.json")["runs"][0]
        streams = (window / "transport.tsv").read_text().splitlines()[1:]
        docs = [(DATA / f"review-{key}.md").read_text() for key in reviews]
        pages[label] = dict(
            events=items["events"],
            stats=scores,
            request=streams,
            query=path,
            mapping=sum(l["kind"] == "emitted_at" for l in items["links"]),
            reviews=docs,
        )
    data = dict(
        pages=pages,
        literal=(DATA / "literal.tsv").read_text(),
        first=read(DATA / "check1.json"),
        controls=read(DATA / "check2.json"),
        restore=read(DATA / "restore-main.json"),
        again=read(DATA / "again.json"),
        build=read(DATA / "build.json")["indexed"],
    )
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    output.write_text(Path(__file__).with_name("report.html").read_text().replace("/*PAYLOAD*/", blob))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    report(a.root, a.output)
