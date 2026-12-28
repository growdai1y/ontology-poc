"""Build one offline, read-only engineering report from an authorized analysis export."""

import argparse
import json
from pathlib import Path

TEMPLATE = Path(__file__).with_suffix(".html")


def render(report):
    """Embed the supplied evidence only. Never resolve paths or fetch linked sources."""
    if not isinstance(report, dict) or not all(
        isinstance(report.get(key), list)
        for key in ("builds", "functions", "edges", "runs", "changes", "limits")
    ):
        raise ValueError("분석 결과의 필수 목록이 없습니다.")
    # HTML parses </script> even in a non-executable data block.
    payload = json.dumps(report, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    payload = payload.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    return TEMPLATE.read_text(encoding="utf-8").replace("__EVIDENCE_JSON__", payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        page = render(json.loads(args.input.read_text(encoding="utf-8-sig")))
        with args.output.open("x", encoding="utf-8") as output:
            output.write(page)
    except (OSError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    print(args.output)


if __name__ == "__main__":
    main()
