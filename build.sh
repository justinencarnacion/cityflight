#!/usr/bin/env bash
# Steps 1-4: download OSM -> prepare geometry -> plan camera -> build scene.blend
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$CF_ROOT/scripts"
mkdir -p "$CF_ROOT/logs"
"$PY" fetch_osm.py "$@"   > "$CF_ROOT/logs/fetch.log" 2>&1;   tail -n 1 "$CF_ROOT/logs/fetch.log"
"$PY" prepare_city.py     > "$CF_ROOT/logs/prepare.log" 2>&1; tail -n 3 "$CF_ROOT/logs/prepare.log"
"$PY" plan_camera.py      > "$CF_ROOT/logs/camera.log" 2>&1;  tail -n 1 "$CF_ROOT/logs/camera.log"
"$BLENDER" -b --factory-startup -P build_scene.py > "$CF_ROOT/logs/build_scene.log" 2>&1
grep -E "^BUILD|Error" "$CF_ROOT/logs/build_scene.log" || true
