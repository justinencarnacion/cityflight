"""Temperature readers shared by the render loop and the minute logger.

CPU: the 'x86_pkg_temp' thermal zone in /sys/class/thermal (millidegrees C).
GPU: nvidia-smi --query-gpu=temperature.gpu.
Standard library only (it is imported inside Blender's Python too).
"""
import glob
import subprocess
import sys
import time


def cpu_temp():
    for zone in glob.glob("/sys/class/thermal/thermal_zone*"):
        try:
            with open(zone + "/type") as f:
                if f.read().strip() != "x86_pkg_temp":
                    continue
            with open(zone + "/temp") as f:
                return int(f.read()) / 1000.0
        except OSError:
            continue
    return None


def gpu_stats():
    """(temperature C, utilization %, memory used MiB) or Nones."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu,utilization.gpu,memory.used",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15).stdout.strip().split(",")
        return tuple(float(x) for x in out[:3])
    except Exception:
        return (None, None, None)


def log_forever(path, interval=60):
    """Append one line per interval: ISO time, CPU C, GPU C, GPU util, VRAM."""
    while True:
        g = gpu_stats()
        line = (f"{time.strftime('%Y-%m-%dT%H:%M:%S')} cpu_c={cpu_temp()} "
                f"gpu_c={g[0]} gpu_util={g[1]} vram_mib={g[2]}\n")
        with open(path, "a") as f:
            f.write(line)
        time.sleep(interval)


if __name__ == "__main__":          # python3 thermal.py logs/thermal.log
    log_forever(sys.argv[1])
