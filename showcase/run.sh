#!/bin/sh
# Reproduce a fixed lab scenario, isolated from every real workspace and team.
set -eu
umask 077
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_OBJECT_DIRECTORY
if [ "$#" -ne 2 ]; then
    echo 'Usage: sh showcase/run.sh /path/to/tizen-input /new/private/output' >&2
    exit 2
fi
root=$(cd "$(dirname "$0")/.." && pwd)
TVKB_REPO=$root
TVKB_TIZEN_ROOT=$(cd "$1" && pwd)
export TVKB_REPO TVKB_TIZEN_ROOT
for exe in git python3 cc chromium ffmpeg; do command -v "$exe" >/dev/null; done
python3 -c 'import playwright.sync_api'
mkdir "$2"
run=$(cd "$2" && pwd)
RUN_HOME="$run/session"
export RUN_HOME
cd "$root"
sh showcase/probe/build.sh "$TVKB_TIZEN_ROOT/gst-plugins-tizen/audiotp/src"
python3 showcase/replay_all.py
python3 showcase/package_run.py "$RUN_HOME/record" "$run"
echo "Open $run/tvkb-walkthrough.html"
