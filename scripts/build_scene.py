"""Step 4 (inside Blender): build the dusk city scene and save scene.blend.

Run:  blender -b --factory-startup -P scripts/build_scene.py

Everything heavy (projection, triangulation, path planning) was done in plain
Python beforehand; this script only turns arrays into meshes, materials,
lights and camera keyframes. All buildings are merged into ONE mesh object:
thousands of separate objects would make Blender and Cycles' BVH build slow,
one big mesh is fast and tiny in VRAM (~100k faces).
"""
import json
import math
import os
import random
import sys

import bpy
from mathutils import Euler, Quaternion, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import DATA, ROOT, load_config  # noqa: E402

CFG = load_config()
SUN_AZIMUTH = 242.0      # degrees from north: early-winter sunset in Tokyo
SUN_ELEVATION = 4.0      # degrees: just before sunset -> long warm shadows
FLOOR_H = 3.4            # window grid cell height (m)
BAY_W = 3.6              # window grid cell width (m)
LIT_FRACTION = 0.22      # share of windows lit at dusk


# --------------------------------------------------------------------------
# small node helpers
# --------------------------------------------------------------------------
def node(nt, kind, loc=(0, 0), **inputs):
    n = nt.nodes.new(kind)
    n.location = loc
    for k, v in inputs.items():
        if k.startswith("op_"):
            setattr(n, k[3:], v)
        else:
            n.inputs[k].default_value = v
    return n


def math_node(nt, op, a=None, b=None, loc=(0, 0)):
    """Math node; a/b are sockets or numbers."""
    n = nt.nodes.new("ShaderNodeMath")
    n.operation = op
    n.location = loc
    for i, v in enumerate((a, b)):
        if v is None:
            continue
        if isinstance(v, (int, float)):
            n.inputs[i].default_value = v
        else:
            nt.links.new(v, n.inputs[i])
    return n.outputs[0]


def new_material(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    out = node(nt, "ShaderNodeOutputMaterial", (900, 0))
    return m, nt, out


def add_haze(nt, shader_socket, out_node):
    """Cheap aerial perspective: blend toward a dusk haze color by camera
    distance (Light Path 'Ray Length' on camera rays). Far cheaper than a
    volumetric fog, and it hides the edge of the downloaded area."""
    lp = node(nt, "ShaderNodeLightPath", (200, -400))
    d = math_node(nt, "DIVIDE", lp.outputs["Ray Length"], 1800.0)
    e = math_node(nt, "EXPONENT", math_node(nt, "MULTIPLY", d, -1.0))
    fog = math_node(nt, "MINIMUM", math_node(nt, "SUBTRACT", 1.0, e), 0.85)
    fog = math_node(nt, "MULTIPLY", fog, lp.outputs["Is Camera Ray"])
    em = node(nt, "ShaderNodeEmission", (500, -300),
              Color=(0.16, 0.11, 0.14, 1), Strength=1.0)
    mix = node(nt, "ShaderNodeMixShader", (700, 0))
    nt.links.new(fog, mix.inputs[0])
    nt.links.new(shader_socket, mix.inputs[1])
    nt.links.new(em.outputs[0], mix.inputs[2])
    nt.links.new(mix.outputs[0], out_node.inputs["Surface"])


def simple_material(name, color, rough=0.8, emit=None, emit_strength=0.0):
    m, nt, out = new_material(name)
    b = node(nt, "ShaderNodeBsdfPrincipled", (300, 0),
             **{"Base Color": (*color, 1), "Roughness": rough})
    if emit:
        b.inputs["Emission Color"].default_value = (*emit, 1)
        b.inputs["Emission Strength"].default_value = emit_strength
    add_haze(nt, b.outputs[0], out)
    return m


def facade_material():
    """Procedural facade: per-building tint + a window grid from UVs.

    UV u = meters along the wall perimeter, v = meters above ground, so a
    window cell is simply floor(u / BAY_W), floor(v / FLOOR_H). Hashing the
    cell id together with the per-building random 'bid' attribute (White
    Noise texture) decides whether that window is lit. No image textures,
    so VRAM use is negligible.
    """
    m, nt, out = new_material("Facade")
    uv = node(nt, "ShaderNodeUVMap", (-1400, 0))
    sep = node(nt, "ShaderNodeSeparateXYZ", (-1200, 0))
    nt.links.new(uv.outputs[0], sep.inputs[0])
    bid = node(nt, "ShaderNodeAttribute", (-1400, 300), op_attribute_name="bid").outputs["Factor"]
    u = math_node(nt, "DIVIDE", sep.outputs[0], BAY_W)
    v = math_node(nt, "DIVIDE", sep.outputs[1], FLOOR_H)
    fu = math_node(nt, "FRACT", u)
    fv = math_node(nt, "FRACT", v)
    # window = inside the cell margins (a rectangle inside each cell)
    inx = math_node(nt, "MULTIPLY", math_node(nt, "GREATER_THAN", fu, 0.14),
                    math_node(nt, "LESS_THAN", fu, 0.86))
    iny = math_node(nt, "MULTIPLY", math_node(nt, "GREATER_THAN", fv, 0.22),
                    math_node(nt, "LESS_THAN", fv, 0.82))
    # skip the ground floor band (shops would need their own look)
    above = math_node(nt, "GREATER_THAN", sep.outputs[1], 4.0)
    win = math_node(nt, "MULTIPLY", math_node(nt, "MULTIPLY", inx, iny), above)
    # random per window cell
    comb = node(nt, "ShaderNodeCombineXYZ", (-600, -300))
    nt.links.new(math_node(nt, "FLOOR", u), comb.inputs[0])
    nt.links.new(math_node(nt, "FLOOR", v), comb.inputs[1])
    nt.links.new(math_node(nt, "MULTIPLY", bid, 997.0), comb.inputs[2])
    noise = node(nt, "ShaderNodeTexWhiteNoise", (-400, -300), op_noise_dimensions="3D")
    nt.links.new(comb.outputs[0], noise.inputs["Vector"])
    lit = math_node(nt, "MULTIPLY", win,
                    math_node(nt, "GREATER_THAN", noise.outputs["Value"], 1.0 - LIT_FRACTION))
    # lit window color: warm (homes) to cool white (offices), per window
    wc = node(nt, "ShaderNodeValToRGB", (-200, -500))
    nt.links.new(noise.outputs["Color"], wc.inputs[0])
    wc.color_ramp.elements[0].color = (1.0, 0.55, 0.22, 1)
    wc.color_ramp.elements[1].color = (0.85, 0.9, 1.0, 1)
    # building body color from bid: concrete greys, beige, blue-grey glass
    bc = node(nt, "ShaderNodeValToRGB", (-200, 300))
    nt.links.new(bid, bc.inputs[0])
    r = bc.color_ramp
    r.elements[0].color = (0.20, 0.21, 0.23, 1)
    r.elements[1].color = (0.27, 0.24, 0.21, 1)
    e = r.elements.new(0.5)
    e.color = (0.12, 0.15, 0.19, 1)
    # unlit window glass: dark, glossy
    body = node(nt, "ShaderNodeMix", (100, 300), op_data_type="RGBA")
    nt.links.new(win, body.inputs["Factor"])
    nt.links.new(bc.outputs[0], body.inputs[6])
    body.inputs[7].default_value = (0.05, 0.06, 0.08, 1)
    rough = node(nt, "ShaderNodeMapRange", (100, 0))
    nt.links.new(win, rough.inputs[0])
    rough.inputs[3].default_value = 0.75     # wall roughness
    rough.inputs[4].default_value = 0.12     # glass roughness
    p = node(nt, "ShaderNodeBsdfPrincipled", (400, 0))
    nt.links.new(body.outputs[2], p.inputs["Base Color"])
    nt.links.new(rough.outputs[0], p.inputs["Roughness"])
    nt.links.new(wc.outputs[0], p.inputs["Emission Color"])
    nt.links.new(math_node(nt, "MULTIPLY", lit, 2.2), p.inputs["Emission Strength"])
    add_haze(nt, p.outputs[0], out)
    return m


def ground_material():
    """Dark ground plus sparse warm 'distant city lights' outside the
    modeled area, so the horizon doesn't look like an empty desert."""
    m, nt, out = new_material("Ground")
    tc = node(nt, "ShaderNodeTexCoord", (-1000, 0))
    sep = node(nt, "ShaderNodeSeparateXYZ", (-800, 0))
    nt.links.new(tc.outputs["Object"], sep.inputs[0])
    half = CFG["area"]["size_m"] / 2
    outside = math_node(nt, "GREATER_THAN",
                        math_node(nt, "MAXIMUM", math_node(nt, "ABSOLUTE", sep.outputs[0]),
                                  math_node(nt, "ABSOLUTE", sep.outputs[1])), half + 20)
    vec = node(nt, "ShaderNodeVectorMath", (-600, -200), op_operation="SNAP")
    nt.links.new(tc.outputs["Object"], vec.inputs[0])
    vec.inputs[1].default_value = (14, 14, 14)
    noise = node(nt, "ShaderNodeTexWhiteNoise", (-400, -200), op_noise_dimensions="3D")
    nt.links.new(vec.outputs[0], noise.inputs["Vector"])
    spark = math_node(nt, "MULTIPLY", outside,
                      math_node(nt, "GREATER_THAN", noise.outputs["Value"], 0.96))
    p = node(nt, "ShaderNodeBsdfPrincipled", (200, 0),
             **{"Base Color": (0.06, 0.06, 0.065, 1), "Roughness": 0.9,
                "Emission Color": (1.0, 0.6, 0.3, 1)})
    nt.links.new(math_node(nt, "MULTIPLY", spark, 2.0), p.inputs["Emission Strength"])
    add_haze(nt, p.outputs[0], out)
    return m


def setup_world():
    """Hand-made dusk gradient: warm horizon -> violet -> deep blue zenith,
    plus a glow around the sun direction. Fully controllable and free to
    evaluate (a physical sky model would also work but is harder to tune)."""
    w = bpy.data.worlds.new("Dusk")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    tc = node(nt, "ShaderNodeTexCoord", (-1000, 0))
    nrm = node(nt, "ShaderNodeVectorMath", (-800, 0), op_operation="NORMALIZE")
    nt.links.new(tc.outputs["Generated"], nrm.inputs[0])
    sep = node(nt, "ShaderNodeSeparateXYZ", (-600, 0))
    nt.links.new(nrm.outputs[0], sep.inputs[0])
    ramp = node(nt, "ShaderNodeValToRGB", (-400, 0))
    nt.links.new(math_node(nt, "MAXIMUM", sep.outputs[2], 0.0), ramp.inputs[0])
    r = ramp.color_ramp
    r.elements[0].color = (1.0, 0.42, 0.16, 1)
    r.elements[1].position = 1.0
    r.elements[1].color = (0.02, 0.04, 0.13, 1)
    for pos, col in ((0.06, (0.75, 0.35, 0.30)), (0.22, (0.25, 0.20, 0.38)),
                     (0.5, (0.06, 0.09, 0.24))):
        r.elements.new(pos).color = (*col, 1)
    # sun glow: dot(view, sun)^k
    sv = sun_vector()
    dot = node(nt, "ShaderNodeVectorMath", (-600, -300), op_operation="DOT_PRODUCT")
    nt.links.new(nrm.outputs[0], dot.inputs[0])
    dot.inputs[1].default_value = sv
    glow = math_node(nt, "POWER", math_node(nt, "MAXIMUM", dot.outputs["Value"], 0.0), 12.0)
    glow = math_node(nt, "MULTIPLY", glow, 2.5)
    gcol = node(nt, "ShaderNodeMix", (-200, -200), op_data_type="RGBA", op_blend_type="ADD")
    gcol.inputs["Factor"].default_value = 1.0
    nt.links.new(ramp.outputs[0], gcol.inputs[6])
    em = node(nt, "ShaderNodeMix", (-400, -400), op_data_type="RGBA")
    nt.links.new(glow, em.inputs["Factor"])
    em.inputs[6].default_value = (0, 0, 0, 1)
    em.inputs[7].default_value = (1.0, 0.5, 0.2, 1)
    nt.links.new(em.outputs[2], gcol.inputs[7])
    bg = node(nt, "ShaderNodeBackground", (0, 0), Strength=0.35)
    nt.links.new(gcol.outputs[2], bg.inputs["Color"])
    out = node(nt, "ShaderNodeOutputWorld", (200, 0))
    nt.links.new(bg.outputs[0], out.inputs["Surface"])


def sun_vector():
    a, e = math.radians(SUN_AZIMUTH), math.radians(SUN_ELEVATION)
    return Vector((math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e)))


# --------------------------------------------------------------------------
# geometry
# --------------------------------------------------------------------------
def mesh_object(name, verts, faces, mats, face_mat=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    for m in mats:
        me.materials.append(m)
    if face_mat:
        me.polygons.foreach_set("material_index", face_mat)
    me.validate(clean_customdata=False)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def ccw(p, a, b, c):
    (x1, y1), (x2, y2), (x3, y3) = p[a], p[b], p[c]
    return (x2 - x1) * (y3 - y1) - (y2 - y1) * (x3 - x1) > 0


def build_buildings(city, facade, roof):
    """Extrusion: every footprint edge becomes a wall quad from minh to h,
    and the precomputed roof triangles are placed at height h."""
    verts, faces, fmat, bids, uvs = [], [], [], [], []
    rng = random.Random(42)
    tops = []
    for b in city["buildings"]:
        h, z0 = b["h"], b["minh"]
        bid = rng.random()
        flat = [tuple(p) for ring in b["rings"] for p in ring]
        # walls
        for ring in b["rings"]:
            n = len(ring)
            along = 0.0
            for i in range(n):
                (x1, y1), (x2, y2) = ring[i], ring[(i + 1) % n]
                seg = math.hypot(x2 - x1, y2 - y1)
                k = len(verts)
                verts += [(x1, y1, z0), (x2, y2, z0), (x2, y2, h), (x1, y1, h)]
                faces.append((k, k + 1, k + 2, k + 3))
                fmat.append(0)
                bids.append(bid)
                uvs += [(along, z0), (along + seg, z0), (along + seg, h), (along, h)]
                along += seg
        # roof
        k = len(verts)
        verts += [(x, y, h) for x, y in flat]
        for a, bb, c in b["tris"]:
            faces.append((k + a, k + bb, k + c) if ccw(flat, a, bb, c) else (k + a, k + c, k + bb))
            fmat.append(1)
            bids.append(bid)
            uvs += [(0, 0)] * 3
        if h > 150:
            tops.append((flat, h))
    ob = mesh_object("Buildings", verts, faces, [facade, roof], fmat)
    me = ob.data
    me.attributes.new("bid", "FLOAT", "FACE").data.foreach_set("value", bids)
    uvl = me.uv_layers.new(name="UVMap")
    uvl.data.foreach_set("uv", [c for uv in uvs for c in uv])
    print(f"BUILD buildings faces={len(faces)} verts={len(verts)}", flush=True)
    return tops


def build_flat(name, layers, z, mat):
    verts, faces = [], []
    for poly in layers:
        flat = [tuple(p) for ring in poly["rings"] for p in ring]
        k = len(verts)
        verts += [(x, y, z) for x, y in flat]
        for a, b, c in poly["tris"]:
            faces.append((k + a, k + b, k + c) if ccw(flat, a, b, c) else (k + a, k + c, k + b))
    if faces:
        mesh_object(name, verts, faces, [mat])


def aviation_lights(tops, mat):
    """Red obstruction lights on the tallest roofs (cheap emissive accent)."""
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=1.6)
    src = bpy.context.active_object
    src.data.materials.append(mat)
    for flat, h in tops:
        for x, y in flat[::max(1, len(flat) // 3)][:3]:
            ob = src.copy()
            ob.location = (x, y, h + 1.5)
            bpy.context.scene.collection.objects.link(ob)
    bpy.data.objects.remove(src)


# --------------------------------------------------------------------------
# camera, lights, render settings
# --------------------------------------------------------------------------
def setup_camera(camj):
    cd = bpy.data.cameras.new("DroneCam")
    cd.lens = camj["lens_mm"]
    cd.clip_start = 1.0
    cd.clip_end = 8000
    cam = bpy.data.objects.new("DroneCam", cd)
    bpy.context.scene.collection.objects.link(cam)
    bpy.context.scene.camera = cam
    prev = Euler((0, 0, 0))
    for f, (p, t, roll) in enumerate(zip(camj["pos"], camj["target"], camj["roll"]), start=1):
        pos, tgt = Vector(p), Vector(t)
        q = (tgt - pos).to_track_quat("-Z", "Y")          # camera looks down -Z
        q = q @ Quaternion((0, 0, 1), roll)               # bank around view axis
        e = q.to_euler("XYZ", prev)                       # avoid 360-degree flips
        prev = e
        cam.location, cam.rotation_euler = pos, e
        cam.keyframe_insert("location", frame=f)
        cam.keyframe_insert("rotation_euler", frame=f)
    # one key per frame: linear interpolation reproduces the planned path exactly
    ad = cam.animation_data.action
    curves = []
    try:
        curves = ad.fcurves
    except AttributeError:   # Blender 5 layered actions
        for layer in ad.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    curves.extend(bag.fcurves)
    for fc in curves:
        for kp in fc.keyframe_points:
            kp.interpolation = "LINEAR"


def setup_sun():
    sd = bpy.data.lights.new("Sun", "SUN")
    sd.energy = 5.0
    sd.color = (1.0, 0.52, 0.26)
    sd.angle = math.radians(1.5)
    sun = bpy.data.objects.new("Sun", sd)
    sun.rotation_euler = (-sun_vector()).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(sun)


def setup_render(camj):
    s = bpy.context.scene
    r = CFG["render"]
    s.render.engine = "CYCLES"
    s.cycles.device = "GPU" if r["device"] == "GPU" else "CPU"
    s.render.resolution_x, s.render.resolution_y = r["resolution_x"], r["resolution_y"]
    s.render.resolution_percentage = 100
    s.render.fps = r["fps"]
    s.frame_start, s.frame_end = 1, camj["frames"]
    c = s.cycles
    c.samples = r["samples"]
    c.use_adaptive_sampling = True
    c.adaptive_threshold = 0.03
    c.use_denoising = r["denoise"]
    c.denoiser = "OPENIMAGEDENOISE"
    # Few bounces: exteriors at dusk get almost nothing from bounce 3+.
    c.max_bounces = 4
    c.diffuse_bounces = 2
    c.glossy_bounces = 2
    c.transmission_bounces = 0
    c.transparent_max_bounces = 2
    c.caustics_reflective = c.caustics_refractive = False
    c.sample_clamp_indirect = 3.0
    s.render.use_persistent_data = True       # keep BVH between frames
    s.render.use_motion_blur = True           # camera-only blur, cheap
    s.render.motion_blur_shutter = 0.4
    s.render.image_settings.file_format = "PNG"
    s.render.image_settings.color_mode = "RGB"
    s.view_settings.view_transform = "AgX"
    s.view_settings.exposure = 0.0


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with open(os.path.join(DATA, "city.json")) as f:
        city = json.load(f)
    with open(os.path.join(DATA, "camera.json")) as f:
        camj = json.load(f)

    facade = facade_material()
    roof = simple_material("Roof", (0.10, 0.10, 0.11), 0.9)
    tops = build_buildings(city, facade, roof)
    # roads, parks and water: plain dark surfaces
    build_flat("Roads", city["roads"], 0.08,
               simple_material("Road", (0.02, 0.02, 0.025), 0.6))
    build_flat("Green", city["green"], 0.05, simple_material("Green", (0.03, 0.06, 0.03)))
    build_flat("Water", city["water"], 0.04, simple_material("Water", (0.01, 0.02, 0.04), 0.05))
    aviation_lights(tops, simple_material("AviationLight", (0.1, 0, 0), 0.5, (1, 0.05, 0.02), 15.0))

    size = CFG["area"]["size_m"]
    bpy.ops.mesh.primitive_plane_add(size=size * 6)
    bpy.context.active_object.data.materials.append(ground_material())

    setup_world()
    setup_sun()
    setup_camera(camj)
    setup_render(camj)
    out = os.path.join(ROOT, "scene.blend")
    bpy.ops.wm.save_as_mainfile(filepath=out)
    print(f"BUILD saved {out}", flush=True)


main()
