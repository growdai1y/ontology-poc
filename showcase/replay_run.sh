#!/usr/bin/env bash
# From repository root. Linux x86_64. Each phase fails closed, no overwrite.
set -euo pipefail
umask 077
if [[ $# != 3 ]]; then
  echo 'usage: bash showcase/replay_run.sh prepare|controls SRPM_CACHE RUN_ROOT' >&2
  exit 2
fi
cache=$(realpath -e -- "$2")
out=$(realpath -m -- "$3")
method=tools/replay/method
(cd "$method" && sha256sum -c SHA256SUMS)
rank_window() {
  local capture=$1 label=$2
  python3 -m tools.replay.export export "$out/source" "$out/index.json" "$capture" "$out/window-$label"
  python3 -m tools.replay.strict "$out/window-$label" "$out/$label"
  python3 -I -B "$method/engine.py" "$out/$label/INPUT.json" --out "$out/$label/OUTPUT.json"
  python3 -m tools.replay.export assign "$out/$label" "$out/$label-left" "$out/$label-right" "$out/$label-key.json"
}
case "$1" in
  prepare)
    mkdir -m 700 -- "$out"
    source tools/clang_lab_env.sh "$out/clang"
    python3 -m tools.replay.restore "$cache" "$out/source" --count 11
    bash tools/replay/build_plugin.sh "$out/source" "$out/lab"
    python3 -m tools.replay.index "$out/source" "$out/cache" "$out/index.json" "$out/lab/build" "$out/lab/build-base"
    python3 -m tools.replay.record "$out/lab" "$out/first" initial
    rank_window "$out/first" incident
    echo 'Assign the two anonymous packets separately. Provide source/gstreamer and one packet per analyst. Keep results outside their inputs.'
    ;;
  controls)
    test -f "$out/incident-key.json"
    for variant in newline letter repeat other restore-main; do
      python3 -m tools.replay.record "$out/lab" "$out/control-$variant" "$variant"
    done
    python3 -m tools.replay.verify "$out/lab" "$out/first" "$out/control" "$out/check.json"
    rank_window "$out/control-other" alternate
    for trial in incident alternate; do
      python3 -m tools.replay.follow "$out/$trial" --private "$out/private" --package gstreamer
    done
    ;;
  *) exit 2 ;;
esac
