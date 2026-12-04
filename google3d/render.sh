#!/usr/bin/env bash
# Full render (resumable) with temperature logging; CPU fallback on GPU
# out-of-memory; runs finish.sh once every frame exists.
set -uo pipefail
source "$(dirname "$0")/env.sh"
mkdir -p frames
"$PY" ../scripts/thermal.py logs/thermal.log & LOGGER=$!
trap 'kill $LOGGER 2>/dev/null' EXIT
N="$("$PY" -c "import json;print(json.load(open('cache/camera_final.json'))['frames'])")" || exit 1
have() { ls frames | grep -cE '^[0-9]{4}\.png$' || true; }
render() {
  "$BLENDER" -b cache/scene.blend --python-exit-code 1 -P ../scripts/render_frames.py -- \
    --out "$G/frames" "$@" > logs/render_last.log 2>&1
  local rc=$?; cat logs/render_last.log >> logs/render.log; return $rc
}
echo "$(date -Is) start, $(have)/$N frames present" >> logs/render.log
echo GPU > output/render_device.txt
if ! render && grep -qiE "out of( gpu| device)? memory" logs/render_last.log; then
  echo "$(date -Is) GPU out of memory -> continuing on CPU" | tee -a logs/render.log
  echo "CPU (fallback after GPU out of memory at frame $(( $(have) + 1 )))" > output/render_device.txt
  render --cpu
fi
if [ "$(have)" -ge "$N" ]; then
  ./finish.sh >> logs/render.log 2>&1 || echo "$(date -Is) FINISH FAILED; cache kept" >> logs/render.log
else
  echo "$(date -Is) only $(have)/$N frames; cache kept, re-run ./render.sh to resume" >> logs/render.log
fi
