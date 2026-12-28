#!/usr/bin/env bash
# Source in Bash. Prefer an existing Clang 19 and Python binding. The fallback
# uses the installed Debian 13 amd64 LLVM and libclang runtimes, without apt.
if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  echo 'usage: source tools/clang_lab_env.sh NEW_DIRECTORY' >&2
  exit 2
fi

_tvkb_clang_lab_ready() {
  [[ $(clang-19 -dumpversion 2>/dev/null) == 19.* ]] || return 1
  python3 -P - <<'PY'
import ctypes.util
import os
from clang import cindex
lib = os.getenv("TVKB_LIBCLANG") or ctypes.util.find_library("clang-19") or "libclang-19.so.1"
cindex.Config.set_library_file(lib)
cindex.Index.create()
PY
}

_tvkb_clang_lab_unpack() {
  local file="${1}_19.1.7-3+b1_amd64.deb"
  curl --proto '=https' --proto-redir '=https' -fsSL --retry 2 \
    "https://deb.debian.org/debian/pool/main/l/llvm-toolchain-19/$file" -o "$file" &&
    printf '%s  %s\n' "$2" "$file" | sha256sum -c - >&2 &&
    dpkg-deb -x "$file" .
}

_tvkb_clang_lab_setup() {
  if [[ $# != 1 || -z $1 ]]; then
    echo 'usage: source tools/clang_lab_env.sh NEW_DIRECTORY' >&2
    return 2
  fi
  if _tvkb_clang_lab_ready 2>/dev/null; then return 0; fi
  local dir package
  for package in libllvm19 libclang1-19; do
    if [[ $(dpkg-query -W -f='${Architecture} ${Version}' "$package") != 'amd64 1:19.1.7-3+b1' ]]; then
      echo "Install matching Clang 19 + Python bindings, or provide Debian 13 amd64 $package 1:19.1.7-3+b1." >&2
      return 1
    fi
  done
  dir=$(realpath -m -- "$1") || return 1
  [[ ! -L $1 ]] && mkdir -m 700 -- "$dir" || return 1
  (
    cd "$dir" || exit 1
    _tvkb_clang_lab_unpack clang-19 bbb74458d782b7792b61b0eed92746df5e6d033778c045cf8c2b3835b7c4efc4 &&
    _tvkb_clang_lab_unpack libclang-common-19-dev 4018e40e2d4144fe38c45822e68cca63c1bf6c7872c3073ebb262ad4b2f9b8bc &&
    _tvkb_clang_lab_unpack libclang-cpp19 a7d2b6df51050834f6ea5c0d5e34869c2298b0bcdaa91eff17ba3db2cd545c47 &&
    _tvkb_clang_lab_unpack python3-clang-19 7aba8b5c76827e9a9b666900142fa5700888c539efafd7408a23e7ea3ca0faf0 &&
    ln -s /usr/lib/x86_64-linux-gnu/libclang-19.so.1 usr/lib/llvm-19/lib/libclang-19.so
  ) || return 1
  local bin="$dir/usr/bin:$PATH"
  local libs="$dir/usr/lib/llvm-19/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  local py="$dir/usr/lib/python3/dist-packages${PYTHONPATH:+:$PYTHONPATH}"
  PATH="$bin" LD_LIBRARY_PATH="$libs" PYTHONPATH="$py" _tvkb_clang_lab_ready || return 1
  export PATH="$bin" LD_LIBRARY_PATH="$libs" PYTHONPATH="$py"
}

if _tvkb_clang_lab_setup "$@"; then
  unset -f _tvkb_clang_lab_setup _tvkb_clang_lab_unpack _tvkb_clang_lab_ready
else
  unset -f _tvkb_clang_lab_setup _tvkb_clang_lab_unpack _tvkb_clang_lab_ready
  return 1
fi
