#!/bin/sh
# Usage: sh build.sh /path/to/tizen-input/gst-plugins-tizen/audiotp/src
# No system installs. When development headers are absent, reuse the installed
# Debian 13 amd64 runtime and extract matching verified development files here.
set -eu
headers_only=0
if [ "${1:-}" = "--headers-only" ]; then
    headers_only=1
else
    src=$(cd "${1:-/workspace/tizen-input/gst-plugins-tizen/audiotp/src}" && pwd)
fi
cd "$(dirname "$0")"
if [ "$headers_only" = 0 ]; then
(
    cd "$src"
    sha256sum --check - <<'HASHES'
278145b72177db0eb87ef321abbdb78807da2ca9700317c3d1757696e047e95e  gstaudiotp.c
cbf0113290fdebd9092bd2921e10be64e70608e06bb523815be75bd9d1d3f99d  gstaudiotp.h
HASHES
) >&2
fi

extract_headers() {
    file=${1##*/}
    if [ ! -f "$file" ]; then
        curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 \
            "https://deb.debian.org/debian/pool/main/g/$1" -o "$file.part"
        printf "%s  %s\n" "$2" "$file.part" | sha256sum --check - >&2
        mv "$file.part" "$file"
    fi
    printf "%s  %s\n" "$2" "$file" | sha256sum --check - >&2
    dpkg-deb -x "$file" headers
}

if command -v pkg-config >/dev/null && pkg-config --exists gstreamer-check-1.0 gstreamer-audio-1.0; then
    # Use the machine's GStreamer toolchain when present.
    set -- $(pkg-config --cflags --libs gstreamer-check-1.0 gstreamer-audio-1.0)
else
    if [ "$(dpkg --print-architecture)" != amd64 ] ||
       [ "$(dpkg-query -W -f='${Version}' libgstreamer1.0-0)" != "1.26.2-2" ] ||
       [ "$(dpkg-query -W -f='${Version}' libgstreamer-plugins-base1.0-0)" != "1.26.2-1+deb13u2" ] ||
       [ "$(dpkg-query -W -f='${Version}' libglib2.0-0t64)" != "2.84.4-3~deb13u5" ]; then
        echo "Provide matching development headers for gstreamer-check-1.0 and gstreamer-audio-1.0 via pkg-config." >&2
        exit 1
    fi
    extract_headers glib2.0/libgio-2.0-dev_2.84.4-3~deb13u5_amd64.deb \
        a9bbd748ddd40a08b336e8d6b1755e698957ac640d081ddc4c330b716c6b89c3
    extract_headers gstreamer1.0/libgstreamer1.0-dev_1.26.2-2_amd64.deb \
        40fbcf46c24fa453c96134bb868b1ad664c7815c0cb512cc0ba3c949371f1296
    extract_headers gst-plugins-base1.0/libgstreamer-plugins-base1.0-dev_1.26.2-1+deb13u2_amd64.deb \
        10e14d146192ffef30f1802a26d973053b2288ede6a6a5a3d94b2f8bcf615755
    set -- -Iheaders/usr/include/gstreamer-1.0 -Iheaders/usr/include/glib-2.0 \
        -Iheaders/usr/lib/x86_64-linux-gnu/glib-2.0/include \
        -l:libgstcheck-1.0.so.0 -l:libgstaudio-1.0.so.0 -l:libgstreamer-1.0.so.0 \
        -l:libgobject-2.0.so.0 -l:libglib-2.0.so.0
fi
if [ "$headers_only" = 1 ]; then exit 0; fi
cc -std=c11 -O1 -Wall -DPACKAGE='"gst-plugins-tizen"' -DVERSION='"1.24.11"' \
    -I"$src" probe.c "$src/gstaudiotp.c" -o probe.new "$@"
mv probe.new probe
