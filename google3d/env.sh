# Source this: Blender/Python/ffmpeg come from the OSM version one directory up.
G="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$G/../env.sh"
cd "$G"; mkdir -p logs output
# encode FRAMEDIR START WIDTH HEIGHT CRF OUTFILE: color grade + attribution overlay
encode() {
  "$PY" scripts/overlay.py "$3" "$4" logs/overlay.png
  "$FFMPEG" -y -framerate 24 -start_number "$2" -i "$1/%04d.png" -i logs/overlay.png \
    -filter_complex "[0:v]eq=contrast=1.07:saturation=1.12:gamma=1.05,colorbalance=rm=0.02:bm=-0.025:rh=0.025:bh=-0.035,vignette=PI/8[g];[g][1:v]overlay=format=auto[v]" \
    -map "[v]" -c:v libx264 -preset slow -crf "$5" -pix_fmt yuv420p -movflags +faststart "$6" \
    > logs/ffmpeg.log 2>&1
}
