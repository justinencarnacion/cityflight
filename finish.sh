#!/usr/bin/env bash
# Encode frames/ -> output/cityflight.mp4 and publish a copy to /tmp/cityflight.mp4
set -euo pipefail
source "$(dirname "$0")/env.sh"
FPS="$("$PY" -c "import tomllib;print(tomllib.load(open('$CF_ROOT/config.toml','rb'))['render']['fps'])")"
mkdir -p "$CF_ROOT/output"
# H.264, CRF 18 (visually lossless-ish), yuv420p for player compatibility,
# +faststart moves the index to the front so it streams/opens instantly.
"$FFMPEG" -y -framerate "$FPS" -i "$CF_ROOT/frames/%04d.png" -c:v libx264 -preset slow \
  -crf 18 -pix_fmt yuv420p -movflags +faststart "$CF_ROOT/output/cityflight.mp4" \
  > "$CF_ROOT/logs/ffmpeg.log" 2>&1
cp "$CF_ROOT/output/cityflight.mp4" /tmp/cityflight.mp4
chmod 644 /tmp/cityflight.mp4
echo "$(date -Is) wrote /tmp/cityflight.mp4 ($(du -h /tmp/cityflight.mp4 | cut -f1))"
