#!/usr/bin/env bash
# This lab compiles only the pinned, public sources. All outputs are private.
set -euo pipefail
umask 077
if [[ $# != 2 ]]; then echo 'usage: bash showcase/code_run.sh INPUT_ROOT NEW_LAB_DIR' >&2; exit 2; fi
src=$(realpath -e "$1")
out=$(realpath -m "$2")
root=$(cd "$(dirname "$0")/.." && pwd)
[[ "$out/" != "$src/"* && "$out/" != "$root/"* ]] || { echo 'Place output outside sources' >&2; exit 1; }
mkdir -m 700 "$out"
cd "$root"
source tools/clang_lab_env.sh "$out/clang"
CC=clang-19 bash tools/build_lab_core.sh "$src" "$out/core"
if [[ -d "$out/core/deps" ]]; then
    export PKG_CONFIG_PATH="$out/core/deps/usr/lib/x86_64-linux-gnu/pkgconfig"
fi
gst="$src/gstreamer/subprojects/gstreamer/gst"
python3 tools/emit_selected_ast.py --build "$out/core/build" --unit "$gst/gstbuffer.c" "$gst/gstpad.c" --out "$out/ast" --cc clang-19
python3 showcase/trace_probe.py --cc clang-19 --source "$src/gst-plugins-tizen/audiotp/src" --core-build "$out/core/build" --with-eos --with-discont --out "$out/traces"
python3 tools/code_evidence.py --core "$out/ast" --traces "$out/traces" --out "$out/evidence"
python3 -m tvkb --home "$out/private" init --config "$out/evidence/activities.json"
python3 -m tvkb --home "$out/private" status > "$out/status.json"
python3 - "$out" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
stats = json.loads((root / 'status.json').read_text())['stats']
report = json.loads((root / 'evidence/report.json').read_text())
expected = len(report['functions']) + len(report['changes']) + len(report['runs'])
expected += sum(e['status'] == 'matched' for r in report['runs'] for e in r['events'])
if any(stats[k] for k in ('errors', 'skipped', 'over_limit', 'shared')) or stats['records'] != expected:
    raise SystemExit('개인 근거 수집 범위 또는 권한 확인 필요 · status.json')
print(f"검증한 개인 기록 {expected}건 · 공유 {stats['shared']}건")
PY
echo "Local report: $out/evidence/report.html"
