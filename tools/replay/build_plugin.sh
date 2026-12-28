#!/usr/bin/env bash
# Usage from the repo root (fresh trusted source export and new build directory):
#   python3 -m tools.replay.restore ../tizen-input/cache ../incident-src --count 11
#   source tools/clang_lab_env.sh ../clang-kit
#   bash tools/replay/build_plugin.sh ../incident-src ../plugin-lab
#
# Linux x86-64, Python 3.11+, Clang 19, Meson 1.x >=1.1, ninja, pkg-config,
# zlib/nettle development files and GStreamer host runtime (base/good/bad).
# Install matching GLib, GStreamer core/base, libxml2 and libdrm development
# files or use the pinned Debian 13 fallback. No system packages are changed.
# Optional TVKB_DEB_CACHE points to verified .deb files named as below.
# In the playback subprocess only, set GST_PLUGIN_SYSTEM_PATH_1_0 to the
# absolute resulting plugins/ directory, GST_PLUGIN_PATH_1_0 to an empty
# string and GST_REGISTRY_1_0 to a fresh private file per build.
set -euo pipefail
umask 077
[[ $# == 2 ]] || { echo "usage: $0 INPUT_ROOT NEW_BUILD_ROOT" >&2; exit 2; }
input=$(realpath -e -- "$1")
projects=$input/gstreamer/subprojects
out=$(realpath -m -- "$2")
[[ -d "$projects/gst-plugins-good" && -d "$projects/gst-plugins-base" &&
   "$out/" != "$input/"* && ! -L "$2" ]] || { echo 'Check source and new output paths' >&2; exit 1; }
if [[ -n ${TVKB_DEB_CACHE:-} ]]; then TVKB_DEB_CACHE=$(realpath -e -- "$TVKB_DEB_CACHE"); fi
export CC=clang-19 PYTHONDONTWRITEBYTECODE=1
command -v clang-19 >/dev/null
pkg-config --exists zlib nettle || { echo 'Install zlib and nettle development headers.' >&2; exit 1; }
mkdir -m 700 -- "$out"
cd "$out"
if ! command -v meson >/dev/null || ! command -v ninja >/dev/null; then
  python3 -m pip install --target "$out/tools" --only-binary :all: --require-hashes -r /dev/stdin <<'REQ'
meson==1.6.1 --hash=sha256:3f41f6b03df56bb76836cc33c94e1a404c3584d48b3259540794a60a21fad1f9
ninja==1.11.1.3 --hash=sha256:a27e78ca71316c8654965ee94b286a98c83877bfebe2607db96897bbfe458af0
REQ
  export PATH="$out/tools/bin:$PATH" PYTHONPATH="$out/tools${PYTHONPATH:+:$PYTHONPATH}"
fi

fetch_headers() {
  local file=${1##*/}
  if [[ -n ${TVKB_DEB_CACHE:-} && -f $TVKB_DEB_CACHE/$file ]]; then
    cp "$TVKB_DEB_CACHE/$file" "$file"
  else
    curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 \
      "https://deb.debian.org/debian/pool/main/$1" -o "$file"
  fi
  printf '%s  %s\n' "$2" "$file" | sha256sum -c -
  dpkg-deb -x "$file" deps
}

if ! pkg-config --exists gstreamer-1.0 gstreamer-pbutils-1.0 gio-2.0 libdrm libxml-2.0 ||
   ! command -v glib-mkenums >/dev/null; then
  version() { dpkg-query -W -f='${Version}' "$1"; }
  if [[ $(dpkg --print-architecture) != amd64 || $(version libglib2.0-0t64) != '2.84.4-3~deb13u5' ||
        $(version libgstreamer1.0-0) != '1.26.2-2' || $(version libgstreamer-plugins-base1.0-0) != '1.26.2-1+deb13u2' ||
        $(version libdrm2) != '2.4.124-2' || $(version libxml2) != '2.12.7+dfsg+really2.9.14-2.1+deb13u3' ]]; then
    echo 'Please provide matching host development files via pkg-config.' >&2; exit 1
  fi
  fetch_headers g/glib2.0/libgio-2.0-dev_2.84.4-3~deb13u5_amd64.deb \
    a9bbd748ddd40a08b336e8d6b1755e698957ac640d081ddc4c330b716c6b89c3
  fetch_headers g/glib2.0/libglib2.0-dev-bin_2.84.4-3~deb13u5_amd64.deb \
    d35ef75a4b04ea10081d484e025b0a4fecd0232ffc0e76403bcd249b3b47e643
  fetch_headers g/glib2.0/libgio-2.0-dev-bin_2.84.4-3~deb13u5_amd64.deb \
    d43dddb9b306cb8427bd383e100b8510da8cfa03b5968624f3787bc66a5a95b8
  fetch_headers g/gstreamer1.0/libgstreamer1.0-dev_1.26.2-2_amd64.deb \
    40fbcf46c24fa453c96134bb868b1ad664c7815c0cb512cc0ba3c949371f1296
  fetch_headers g/gst-plugins-base1.0/libgstreamer-plugins-base1.0-dev_1.26.2-1+deb13u2_amd64.deb \
    10e14d146192ffef30f1802a26d973053b2288ede6a6a5a3d94b2f8bcf615755
  fetch_headers libx/libxml2/libxml2-dev_2.12.7+dfsg+really2.9.14-2.1+deb13u3_amd64.deb \
    2d1a5825cabb43cf4be6848a4acc4a73c50d9c3740ab0c76e2fed80a3e5c6398
  fetch_headers libd/libdrm/libdrm-dev_2.4.124-2_amd64.deb \
    83b84b1207c4dda3d64ebad7725a7ad237c69c870668db3b01eabad1052f0dcb
  lib="$out/deps/usr/lib/x86_64-linux-gnu"
  # Link the locally extracted development names to host runtime libraries.
  for dev in "$lib"/*.so; do
    [[ -L $dev ]] || continue
    soname=$(readlink "$dev")
    if [[ $soname != */* && -f /usr/lib/x86_64-linux-gnu/$soname && ! -e $lib/$soname ]]; then
      ln -s "/usr/lib/x86_64-linux-gnu/$soname" "$lib/$soname"
    fi
  done
  # This shared-only build needs neither static archives nor GL components.
  mkdir unused
  mv "$lib"/pkgconfig/gstreamer-gl*.pc unused/
  sed -i -e 's|^prefix=/usr|prefix=${pcfiledir}/../../..|' -e '/^Requires.private:/d' "$lib"/pkgconfig/*.pc
  export PKG_CONFIG_PATH="$lib/pkgconfig" PATH="$out/deps/usr/bin:$PATH"
fi

opts=(--wrap-mode=nofallback -Dauto_features=disabled -Dtv-profile=true -Dtbm=false -Dbuildtype=debug)
meson setup "${opts[@]}" -Dadaptivedemux2=enabled build "$projects/gst-plugins-good"
ninja -C build -j"${JOBS:-4}" ext/adaptivedemux2/libgstadaptivedemux2.so
meson setup "${opts[@]}" -Dtypefind=enabled build-base "$projects/gst-plugins-base"
(
  cd build-base
  # Keep all five Meson translation units. Link directly against the host
  # pbutils, video, audio and tag libs instead of adding four local runtimes.
  so=gst/typefind/libgsttypefindfunctions.so
  objects=("$so".p/gsttypefindfunctions{,data,plugin,riff,startwith}.c.o)
  ninja -j"${JOBS:-4}" "${objects[@]}"
  libs=$(pkg-config --libs gstreamer-pbutils-1.0 gstreamer-base-1.0 gstreamer-tag-1.0)
  "$CC" -o "$so" "${objects[@]}" -Wl,--as-needed -Wl,--no-undefined -shared -fPIC \
    -Wl,-soname,libgsttypefindfunctions.so -Wl,-Bsymbolic-functions -Wl,-z,nodelete $libs
)
mkdir plugins
system=/usr/lib/x86_64-linux-gnu/gstreamer-1.0
[[ -f $system/libgstplayback.so ]] || { echo 'Host playback plugin missing' >&2; exit 1; }
for plugin in "$system"/*.so; do
  case "${plugin##*/}" in
    libgstadaptivedemux2.so|libgsttypefindfunctions.so) continue ;;
  esac
  ln -s "$plugin" plugins/
done
ln -s "$out/build/ext/adaptivedemux2/libgstadaptivedemux2.so" plugins/
ln -s "$out/build-base/gst/typefind/libgsttypefindfunctions.so" plugins/
sha256sum plugins/libgst{adaptivedemux2,typefindfunctions}.so
echo "Private plugin directory: $out/plugins"
