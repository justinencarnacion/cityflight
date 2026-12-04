"""Step 5 (inside Blender): render frames one by one, resumable and thermal-aware.

Run:  blender -b scene.blend -P scripts/render_frames.py -- [options]
  --out DIR        output folder (default frames/)
  --frames A-B     frame range (default: whole animation)
  --height H       render at H pixels tall, keeping the aspect (e.g. 480)
  --samples N      override Cycles samples
  --cpu            force CPU rendering

Why a Python loop instead of `blender -a`? Between frames we can (1) skip
frames that already exist (resume after a crash/reboot), (2) check CPU/GPU
temperatures and wait while the laptop is too hot, and (3) write each frame to
a temp file and rename it, so a half-written PNG never counts as "done".
"""
import argparse
import os
import sys
import time

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import FRAMES, load_config  # noqa: E402
from thermal import cpu_temp, gpu_stats  # noqa: E402


def parse():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=FRAMES)
    ap.add_argument("--frames")
    ap.add_argument("--height", type=int)
    ap.add_argument("--samples", type=int)
    ap.add_argument("--cpu", action="store_true")
    return ap.parse_args(argv)


def enable_gpu(scene, use_cpu):
    if use_cpu:
        scene.cycles.device = "CPU"
        return "CPU"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "CUDA"
    prefs.get_devices()
    cuda = [d for d in prefs.devices if d.type == "CUDA"]
    for d in prefs.devices:
        d.use = d.type == "CUDA"          # GPU only: CPU+GPU hybrid heats the laptop more
    if not cuda:
        print("RENDER no CUDA device found -> CPU", flush=True)
        scene.cycles.device = "CPU"
        return "CPU"
    scene.cycles.device = "GPU"
    return cuda[0].name


def wait_until_cool(th):
    while True:
        c = cpu_temp()
        g = gpu_stats()[0]
        hot = (c is not None and c > th["cpu_max_c"]) or (g is not None and g > th["gpu_max_c"])
        if not hot:
            return
        print(f"THERMAL pause cpu={c} gpu={g} -> sleeping {th['cooldown_s']} s", flush=True)
        time.sleep(th["cooldown_s"])


def main():
    a = parse()
    cfg = load_config()
    s = bpy.context.scene
    dev = enable_gpu(s, a.cpu)
    if a.height:
        r = s.render
        r.resolution_x = round(r.resolution_x * a.height / r.resolution_y / 2) * 2
        r.resolution_y = a.height
    if a.samples:
        s.cycles.samples = a.samples
    first, last = s.frame_start, s.frame_end
    if a.frames:
        first, last = (int(x) for x in a.frames.split("-"))
    os.makedirs(a.out, exist_ok=True)
    print(f"RENDER device={dev} frames={first}-{last} samples={s.cycles.samples} "
          f"res={s.render.resolution_x}x{s.render.resolution_y}",
          flush=True)

    todo = [f for f in range(first, last + 1)
            if not os.path.exists(os.path.join(a.out, f"{f:04d}.png"))]
    print(f"RENDER {len(todo)} frames to do ({last - first + 1 - len(todo)} already exist)", flush=True)
    times = []
    for n, f in enumerate(todo):
        wait_until_cool(cfg["thermal"])
        final = os.path.join(a.out, f"{f:04d}.png")
        tmp = os.path.join(a.out, f"_tmp_{f:04d}.png")
        s.frame_set(f)
        s.render.filepath = tmp
        t0 = time.time()
        bpy.ops.render.render(write_still=True)
        os.replace(tmp, final)
        times.append(time.time() - t0)
        avg = sum(times[-20:]) / len(times[-20:])
        eta = avg * (len(todo) - n - 1) / 60
        print(f"FRAME {f} {times[-1]:.1f}s avg={avg:.1f}s done={n + 1}/{len(todo)} "
              f"eta={eta:.0f}min cpu={cpu_temp()} gpu={gpu_stats()[0]}", flush=True)
    print("RENDER complete", flush=True)


main()
