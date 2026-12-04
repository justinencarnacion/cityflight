"""Probe: list Cycles devices and render one tiny frame on CUDA. Run with blender -b -P."""
import bpy, time, sys
p = bpy.context.preferences.addons["cycles"].preferences
for backend in ("CUDA", "OPTIX"):
    try:
        p.compute_device_type = backend; p.get_devices()
        print("PROBE", backend, [(d.name, d.type) for d in p.devices if d.type == backend])
    except Exception as e:
        print("PROBE", backend, "error", e)
p.compute_device_type = "CUDA"; p.get_devices()
for d in p.devices: d.use = (d.type == "CUDA")
s = bpy.context.scene; s.render.engine = "CYCLES"; s.cycles.device = "GPU"
s.cycles.samples = 16; s.render.resolution_x = 320; s.render.resolution_y = 180
s.render.filepath = sys.argv[-1]
t = time.time(); bpy.ops.render.render(write_still=True); print("PROBE render_s", round(time.time() - t, 2))
