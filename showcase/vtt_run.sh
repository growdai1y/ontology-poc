#!/usr/bin/env bash
# Usage: bash showcase/vtt_run.sh INPUT_ROOT NEW_OUT [EXISTING_LAB_CORE_BUILD]
set -euo pipefail
umask 077
[[ $# -eq 2 || $# -eq 3 ]] || { echo 'INPUT_ROOT NEW_OUT [EXISTING_LAB_CORE_BUILD]' >&2; exit 2; }
src=$(realpath -e "$1")
out=$(realpath -m "$2")
root=$(cd "$(dirname "$0")/.." && pwd)
[[ ! -e "$out" && "$out/" != "$src/"* && "$out/" != "$root/"* ]] || exit 2
if [[ $# == 3 ]]; then b=$(realpath -e "$3"); fi
cd "$root"
command -v ffmpeg >/dev/null
if ! pkg-config --exists gstreamer-1.0 && [[ ! -d showcase/probe/headers/usr ]]; then
    sh showcase/probe/build.sh --headers-only
fi
mkdir -m 700 "$out"
source tools/clang_lab_env.sh "$out/clang"
export CC=clang-19
if [[ $# == 2 ]]; then
    bash tools/build_lab_core.sh "$src" "$out/core"
    b="$out/core/build"
fi
python3 tools/vtt_demo.py "$src" "$out/result" "$b"
