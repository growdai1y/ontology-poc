#!/usr/bin/env bash
# Reconstruct only the target sources. Diagnose first. Validate in separate processes.
set -euo pipefail
umask 077
if [[ $# != 2 && $# != 3 ]]; then
    echo 'usage: bash showcase/issue_run.sh INPUT_ROOT NEW_OUTPUT [EXISTING_LAB_CORE_BUILD]' >&2
    exit 2
fi
src=$(realpath -e "$1")
out=$(realpath -m "$2")
root=$(cd "$(dirname "$0")/.." && pwd)
[[ "$out/" != "$src/"* && "$out/" != "$root/"* ]] || exit 2
if [[ $# == 3 ]]; then b=$(realpath -e "$3"); fi
mkdir -m 700 "$out"
cd "$root"
source tools/clang_lab_env.sh "$out/clang"
export CC=clang-19
if [[ $# == 2 ]]; then
    bash tools/build_lab_core.sh "$src" "$out/core"
    b="$out/core/build"
fi
if [[ -d "$b/../deps" ]]; then
    export PKG_CONFIG_PATH="$b/../deps/usr/lib/x86_64-linux-gnu/pkgconfig"
fi
old="$out/before"
python3 tools/issue_snapshot.py "$src" "$old"
p="$src/gstreamer/subprojects/gstreamer"
base="$src/gstreamer/subprojects/gst-plugins-base/gst-libs"
mkdir -p "$out/include/gst/sdp" "$out/include/gst/pbutils"
cp "$old/gstsdpmessage.h" "$out/include/gst/sdp/"
printf '#include <gst/pbutils/codec-utils.h>\n' > "$out/include/gst/pbutils/pbutils.h"
read -r -a flags <<< "$(pkg-config --cflags gio-2.0)"
clang-19 -std=c11 -Werror=implicit-function-declaration -ffunction-sections \
    -I"$out/include" -I"$b" -I"$b/libs" -I"$p" -I"$p/libs" -I"$base" -I"$base/gst/sdp" \
    "${flags[@]}" -emit-ast "$old/gstsdpmessage.c" -o "$out/gstsdpmessage.ast"
python3 tools/issue_advice.py "$old" "$out/gstsdpmessage.ast" "$out/investigation.json"
sha256sum "$out/investigation.json" "$out/investigation.md" > "$out/investigation.sha256"
python3 tools/sdp_probe.py --source "$src" --core-build "$b" --before "$old" --out "$out/test.json" > /dev/null
sha256sum -c "$out/investigation.sha256"
python3 tools/issue_result.py "$src" "$out"
