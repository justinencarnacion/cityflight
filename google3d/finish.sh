#!/usr/bin/env bash
# Encode, verify, publish to /tmp, and only then delete the Google tile cache.
set -euo pipefail
source "$(dirname "$0")/env.sh"
N="$("$PY" -c "import json;print(json.load(open('cache/camera_final.json'))['frames'])")"
OUTMP4=output/cityflight-google3d.mp4
encode frames 1 1280 720 18 "$OUTMP4"
GOT="$("$FFMPEG" -i "$OUTMP4" -map 0:v -f null - 2>&1 | tr '\r' '\n' | grep -oE 'frame= *[0-9]+' | tail -1 | grep -oE '[0-9]+')"
[ "$GOT" -eq "$N" ] || { echo "encode check failed: $GOT/$N frames"; exit 1; }
cp "$OUTMP4" /tmp/cityflight-google3d.mp4
chmod 644 /tmp/cityflight-google3d.mp4
cmp "$OUTMP4" /tmp/cityflight-google3d.mp4
rm -rf "${G:?}/cache"
echo "$(date -Is) wrote /tmp/cityflight-google3d.mp4 ($GOT frames, $(du -h "$OUTMP4" | cut -f1)); tile cache deleted"
