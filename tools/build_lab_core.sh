#!/usr/bin/env bash
# Linux host experiment only. After tools/fetch_tizen.py, run
#   CC=clang-19 bash tools/build_lab_core.sh /path/to/tizen-input /new/lab
# Requires a C toolchain, Python, pkg-config and GLib dev tools. Debian 13
# amd64 can use the isolated fallback below. No system installs or source edits.
set -euo pipefail
if [[ $# != 2 ]]; then echo "usage: $0 INPUT_ROOT NEW_LAB" >&2; exit 2; fi
root=$(realpath -e "$1")
lab=$(realpath -m "$2")
src=$root/gstreamer/subprojects/gstreamer
audio=$root/gstreamer/subprojects/gst-plugins-base/gst-libs/gst/audio
export CC=${CC:-clang-19}
command -v "$CC" >/dev/null || { echo "Missing compiler: $CC" >&2; exit 1; }
# Validate the two pinned SRPM subtrees before running their build recipes.
[[ "$lab/" != "$root/"* ]] || { echo 'Place lab outside source tree' >&2; exit 1; }
(
  cd "$root/gstreamer/subprojects"
  parts=(gstreamer gst-plugins-base/gst-libs/gst/audio)
  [[ -z "$(find "${parts[@]}" -type l -print -quit)" ]]
  digest=$(find "${parts[@]}" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum)
  [[ ${digest%% *} = 8649366ec885705c1767d79e8f2edc4b13f17c5bfbf7b682fe39f784f5a414b9 ]] ||
    { echo 'Expected pristine patched gstreamer 1.24.11-40 export' >&2; exit 1; }
)
mkdir -m 700 "$lab"
cd "$lab"
if ! command -v meson >/dev/null || ! command -v ninja >/dev/null; then
  python3 -m pip install --target "$lab/tools" --only-binary :all: --require-hashes -r /dev/stdin <<'REQ'
meson==1.6.1 --hash=sha256:3f41f6b03df56bb76836cc33c94e1a404c3584d48b3259540794a60a21fad1f9
ninja==1.11.1.3 --hash=sha256:a27e78ca71316c8654965ee94b286a98c83877bfebe2607db96897bbfe458af0
REQ
  export PATH="$lab/tools/bin:$PATH" PYTHONPATH="$lab/tools${PYTHONPATH:+:$PYTHONPATH}"
fi
if ! pkg-config --exists glib-2.0 gobject-2.0 gmodule-no-export-2.0 gio-unix-2.0 ||
   ! command -v glib-mkenums >/dev/null || ! command -v glib-genmarshal >/dev/null; then
  version='2.84.4-3~deb13u5'
  if [[ $(dpkg --print-architecture) != amd64 || $(dpkg-query -W -f='${Version}' libglib2.0-0t64) != "$version" ]]; then
    echo 'Provide matching GLib development files and tools.' >&2; exit 1
  fi
  fetch_dev() {
    local file="${1}_${version}_amd64.deb"
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 \
      "https://deb.debian.org/debian/pool/main/g/glib2.0/$file" -o "$file"
    printf '%s  %s\n' "$2" "$file" | sha256sum -c -
    dpkg-deb -x "$file" deps
  }
  fetch_dev libgio-2.0-dev a9bbd748ddd40a08b336e8d6b1755e698957ac640d081ddc4c330b716c6b89c3
  fetch_dev libglib2.0-dev-bin d35ef75a4b04ea10081d484e025b0a4fecd0232ffc0e76403bcd249b3b47e643
  fetch_dev libgio-2.0-dev-bin d43dddb9b306cb8427bd383e100b8510da8cfa03b5968624f3787bc66a5a95b8
  lib=deps/usr/lib/x86_64-linux-gnu
  for so in /usr/lib/x86_64-linux-gnu/libg{lib,module,object,io,thread}-2.0.so.0; do
    ln -s "$so" "$lib/"
  done
  # Only link shared GLib. Drop static-only dependencies in this local overlay.
  sed -i -e 's|^prefix=/usr|prefix=${pcfiledir}/../../..|' -e '/^Requires.private:/d' "$lib"/pkgconfig/*.pc
  export PKG_CONFIG_PATH="$lab/$lib/pkgconfig" PATH="$lab/deps/usr/bin:$PATH"
fi
meson setup --wrap-mode=nofallback -Dauto_features=disabled -Dtv-profile=true \
  -Ddlog=false -Dgst_parse=false -Dcheck=enabled -Dbuildtype=debug build "$src"
ninja -C build -j"${JOBS:-4}" gst/libgstreamer-1.0.so.0.2411.0 \
  libs/gst/check/libgstcheck-1.0.so.0.2411.0
grep -q '^#define TIZEN_PROFILE_TV' build/config.h
# audiotp only uses audio header macros. Generate the enum declarations from
# the release's audio_mkenum_headers recipe without linking host libgstaudio.
mkdir build/gst/audio
(
  cd "$audio"
  mapfile -t headers < <(sed -n "/^audio_mkenum_headers = /,/^\])/ s/^  '\([-a-z0-9]*\.h\)',.*/\1/p" meson.build)
  [[ ${#headers[@]} = 16 ]]
  glib-mkenums --fhead '#pragma once\n#include <glib-object.h>\n#include <gst/audio/audio-prelude.h>\nG_BEGIN_DECLS\n' \
    --vhead 'GST_AUDIO_API\nGType @enum_name@_get_type (void);\n#define @ENUMPREFIX@_TYPE_@ENUMSHORT@ (@enum_name@_get_type())\n' \
    --ftail 'G_END_DECLS\n' "${headers[@]}"
) > build/gst/audio/audio-enumtypes.h
echo "Linux TV-profile core and check (gst_parse, dlog off): $lab/build"
sha256sum build/compile_commands.json build/gst/libgstreamer-1.0.so build/libs/gst/check/libgstcheck-1.0.so
