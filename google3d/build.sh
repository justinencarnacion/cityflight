#!/usr/bin/env bash
# Plan the camera, fetch + select tiles (one root request), build cache/scene.blend.
set -euo pipefail
source "$(dirname "$0")/env.sh"
[ -f ../data/city.json ] || ../build.sh > logs/osm.log 2>&1
"$PY" scripts/plan.py | tee logs/plan.log
"$PY" scripts/fetch_tiles.py > logs/fetch.log 2>&1 || { tail -n 5 logs/fetch.log; exit 1; }
grep -E "^(SELECT done|CONVERT|CLEARANCE|API)" logs/fetch.log
"$BLENDER" -b --python-exit-code 1 -P scripts/build_scene.py > logs/build.log 2>&1
grep "^BUILD" logs/build.log
