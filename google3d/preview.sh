#!/usr/bin/env bash
# First ~2 s at 480p, 8 samples (optional arg: frame range A-B) -> preview/preview.mp4
set -euo pipefail
source "$(dirname "$0")/env.sh"
FR="${1:-1-48}"
rm -rf "${G:?}/preview"; mkdir -p preview
"$BLENDER" -b cache/scene.blend --python-exit-code 1 -P ../scripts/render_frames.py -- \
  --out "$G/preview/frames" --frames "$FR" --height 480 --samples 8 > logs/preview.log 2>&1
grep "^FRAME" logs/preview.log | tail -n 1
encode preview/frames "${FR%-*}" 854 480 22 preview/preview.mp4
echo "preview: $G/preview/preview.mp4"
