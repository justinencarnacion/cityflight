# Paths shared by the shell scripts (source this file).
CF_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BLENDER="${BLENDER:-$(ls -d "$CF_ROOT"/tools/blender-*-linux-x64 | sort -V | tail -1)/blender}"
PY="$CF_ROOT/.venv/bin/python"
FFMPEG="$("$PY" -c 'import imageio_ffmpeg as f; print(f.get_ffmpeg_exe())')"
