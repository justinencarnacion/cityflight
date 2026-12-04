#!/usr/bin/env bash
# Quick check: first ~2 s at 480p, 16 samples (optional arg: frame range A-B) -> preview/preview.mp4
set -euo pipefail
source "$(dirname "$0")/env.sh"
FR="${1:-1-48}"
rm -rf "${CF_ROOT:?}/preview"; mkdir -p "$CF_ROOT/preview"
"$BLENDER" -b "$CF_ROOT/scene.blend" -P "$CF_ROOT/scripts/render_frames.py" -- \
  --out "$CF_ROOT/preview/frames" --frames "$FR" --height 480 --samples 16 \
  > "$CF_ROOT/logs/preview.log" 2>&1
grep -E "^RENDER|Error" "$CF_ROOT/logs/preview.log"; grep "^FRAME" "$CF_ROOT/logs/preview.log" | tail -n 1
START="${FR%-*}"
"$FFMPEG" -y -framerate 24 -start_number "$START" -i "$CF_ROOT/preview/frames/%04d.png" \
  -c:v libx264 -pix_fmt yuv420p -crf 23 "$CF_ROOT/preview/preview.mp4" > "$CF_ROOT/logs/preview_ffmpeg.log" 2>&1
echo "preview: $CF_ROOT/preview/preview.mp4"
