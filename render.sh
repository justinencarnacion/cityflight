#!/usr/bin/env bash
# Full render: thermal logger + resumable frame loop, then finish.sh when all
# frames exist. Safe to re-run: finished frames are skipped.
set -uo pipefail
source "$(dirname "$0")/env.sh"
cd "$CF_ROOT"; mkdir -p logs frames
"$PY" scripts/thermal.py logs/thermal.log & LOGGER=$!
trap 'kill $LOGGER 2>/dev/null' EXIT
"$BLENDER" -b scene.blend -P scripts/render_frames.py -- "$@" >> logs/render.log 2>&1
N="$("$PY" -c "import json;print(json.load(open('data/camera.json'))['frames'])")"
HAVE="$(ls frames | grep -cE '^[0-9]{4}\.png$' || true)"
if [ "$HAVE" -ge "$N" ]; then
  ./finish.sh >> logs/render.log 2>&1
else
  echo "$(date -Is) only $HAVE/$N frames present; re-run ./render.sh to resume" >> logs/render.log
fi
