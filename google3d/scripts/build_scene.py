"""Step 3 (inside Blender): converted tiles -> cache/scene.blend.

Photogrammetry textures already contain real sunlight and shadows, so every
tile is a flat emission surface (no lamps, no bounces). Depth comes from a
distance haze mixed in the shader; its color is shared with the sky.
"""
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Euler, Quaternion, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gcommon import CACHE, config  # noqa: E402

CFG = config()
SUN_AZ, SUN_EL = math.radians(245), math.radians(12)    # only tints sky and haze
TINT = (1.07, 0.99, 0.88)                               # late-afternoon warmth
HAZE_START, HAZE_LEN = 250.0, 3200.0                    # meters


def lin(r, g, b):
    return tuple(((c / 255 + 0.055) / 1.055) ** 2.4 for c in (r, g, b)) + (1.0,)


def node(nt, kind, **props):
    n = nt.nodes.new(kind)
    for k, v in props.items():
        setattr(n, k, v)
    return n


def math_node(nt, op, a, b=None):
    n = node(nt, "ShaderNodeMath", operation=op)
    for i, v in enumerate((a, b)):
        if v is None:
            continue
        if isinstance(v, (int, float)):
            n.inputs[i].default_value = v
        else:
            nt.links.new(v, n.inputs[i])
    return n.outputs[0]


def mix(nt, fac, a, b, blend="MIX"):
    n = node(nt, "ShaderNodeMix", data_type="RGBA", blend_type=blend)
    for sock, v in ((n.inputs[0], fac), (n.inputs[6], a), (n.inputs[7], b)):
        if isinstance(v, (int, float, tuple)):
            sock.default_value = v
        else:
            nt.links.new(v, sock)
    return n.outputs[2]


def haze_group():
    """Haze/horizon color as a function of view direction (warmer toward the sun)."""
    g = bpy.data.node_groups.new("HazeColor", "ShaderNodeTree")
    g.interface.new_socket("Direction", in_out="INPUT", socket_type="NodeSocketVector")
    g.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    gi, go = g.nodes.new("NodeGroupInput"), g.nodes.new("NodeGroupOutput")
    dot = node(g, "ShaderNodeVectorMath", operation="DOT_PRODUCT")
    g.links.new(gi.outputs[0], dot.inputs[0])
    dot.inputs[1].default_value = (math.sin(SUN_AZ), math.cos(SUN_AZ), 0)
    f = math_node(g, "POWER", math_node(g, "MAXIMUM", dot.outputs["Value"], 0.0), 2.5)
    g.links.new(mix(g, f, lin(184, 196, 212), lin(242, 207, 165)), go.inputs[0])
    return g


def haze_color(nt, group, direction):
    n = node(nt, "ShaderNodeGroup")
    n.node_tree = group
    nt.links.new(direction, n.inputs[0])
    return n.outputs[0]


def haze_tree(group):
    """Shared shader group: surface color -> tinted, hazed emission."""
    g = bpy.data.node_groups.new("TileShade", "ShaderNodeTree")
    g.interface.new_socket("Color", in_out="INPUT", socket_type="NodeSocketColor")
    g.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    gi, go = g.nodes.new("NodeGroupInput"), g.nodes.new("NodeGroupOutput")
    col = mix(g, 1.0, gi.outputs[0], TINT + (1.0,), "MULTIPLY")
    length = g.nodes.new("ShaderNodeLightPath").outputs["Ray Length"]
    d = math_node(g, "MAXIMUM", math_node(g, "SUBTRACT", length, HAZE_START), 0.0)
    fac = math_node(g, "SUBTRACT", 1.0,
                    math_node(g, "EXPONENT", math_node(g, "MULTIPLY", d, -1.0 / HAZE_LEN)))
    geo = g.nodes.new("ShaderNodeNewGeometry")
    view = node(g, "ShaderNodeVectorMath", operation="SCALE")
    g.links.new(geo.outputs["Incoming"], view.inputs[0])
    view.inputs["Scale"].default_value = -1.0
    col = mix(g, fac, col, haze_color(g, group, view.outputs[0]))
    em = g.nodes.new("ShaderNodeEmission")
    g.links.new(col, em.inputs["Color"])
    g.links.new(em.outputs[0], go.inputs[0])
    return g


def material(name, shade, tex):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    nt.nodes.clear()
    sg = node(nt, "ShaderNodeGroup")
    sg.node_tree = shade
    if tex:
        t = node(nt, "ShaderNodeTexImage", extension="EXTEND")
        t.image = bpy.data.images.load(tex)
        nt.links.new(t.outputs["Color"], sg.inputs[0])
    else:
        sg.inputs[0].default_value = lin(120, 118, 112)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(sg.outputs[0], out.inputs["Surface"])
    return m


def add_tile(i, part, shade):
    d = np.load(part["mesh"])
    v, uv, f = d["v"], d["uv"], d["f"]
    me = bpy.data.meshes.new(f"t{i}")
    me.vertices.add(len(v))
    me.vertices.foreach_set("co", v.astype(np.float32).ravel())
    me.loops.add(f.size)
    me.loops.foreach_set("vertex_index", f.astype(np.int32).ravel())
    me.polygons.add(len(f))
    me.polygons.foreach_set("loop_start", np.arange(0, f.size, 3, dtype=np.int32))
    layer = me.uv_layers.new(name="UVMap")
    luv = uv[f.ravel()].astype(np.float32)
    luv[:, 1] = 1.0 - luv[:, 1]                    # glTF UV origin is top-left
    layer.uv.foreach_set("vector", luv.ravel())
    me.update(calc_edges=True)
    me.materials.append(material(f"m{i}", shade, part["tex"]))
    bpy.context.scene.collection.objects.link(bpy.data.objects.new(f"t{i}", me))


def setup_world(group):
    w = bpy.data.worlds.new("Sky")
    bpy.context.scene.world = w
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    ray = nt.nodes.new("ShaderNodeTexCoord").outputs["Generated"]   # view direction
    z = node(nt, "ShaderNodeSeparateXYZ")
    nt.links.new(ray, z.inputs[0])
    up = math_node(nt, "MAXIMUM", z.outputs["Z"], 0.0)
    low = mix(nt, math_node(nt, "MINIMUM", math_node(nt, "MULTIPLY", up, 6.0), 1.0),
              haze_color(nt, group, ray), lin(150, 185, 225))
    col = mix(nt, math_node(nt, "MINIMUM", math_node(nt, "MULTIPLY", up, 1.8), 1.0),
              low, lin(82, 128, 192))
    bg = nt.nodes.new("ShaderNodeBackground")
    nt.links.new(col, bg.inputs["Color"])
    out = nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(bg.outputs[0], out.inputs["Surface"])


def setup_camera(camj):                              # same keying as the OSM version
    cd = bpy.data.cameras.new("DroneCam")
    cd.lens = camj["lens_mm"]
    cd.clip_start, cd.clip_end = 2.0, 30000
    cam = bpy.data.objects.new("DroneCam", cd)
    s = bpy.context.scene
    s.collection.objects.link(cam)
    s.camera = cam
    prev = Euler((0, 0, 0))
    bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
    for f, (p, t, roll) in enumerate(zip(camj["pos"], camj["target"], camj["roll"]), start=1):
        pos, tgt = Vector(p), Vector(t)
        q = (tgt - pos).to_track_quat("-Z", "Y") @ Quaternion((0, 0, 1), roll)
        prev = q.to_euler("XYZ", prev)
        cam.location, cam.rotation_euler = pos, prev
        cam.keyframe_insert("location", frame=f)
        cam.keyframe_insert("rotation_euler", frame=f)


def setup_render(frames):
    s = bpy.context.scene
    r = CFG["render"]
    s.render.engine = "CYCLES"
    s.render.resolution_x, s.render.resolution_y = r["resolution_x"], r["resolution_y"]
    s.render.fps = r["fps"]
    s.frame_start, s.frame_end = 1, frames
    c = s.cycles
    c.samples = r["samples"]
    c.use_adaptive_sampling = True
    c.adaptive_threshold = 0.01
    c.use_denoising = True
    c.denoiser = "OPENIMAGEDENOISE"
    c.denoising_input_passes = "RGB_ALBEDO_NORMAL"
    c.max_bounces = c.diffuse_bounces = c.glossy_bounces = c.transmission_bounces = 0
    c.filter_width = 1.4
    s.render.use_persistent_data = True
    s.render.use_motion_blur = True
    s.render.motion_blur_shutter = 0.4
    s.render.image_settings.file_format = "PNG"
    s.render.image_settings.color_mode = "RGB"
    s.view_settings.view_transform = "Standard"      # textures are display-referred


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with open(os.path.join(CACHE, "index.json")) as f:
        index = json.load(f)
    with open(os.path.join(CACHE, "camera_final.json")) as f:
        camj = json.load(f)
    hg = haze_group()
    shade = haze_tree(hg)
    for i, part in enumerate(index):
        add_tile(i, part, shade)
    # catch-all ground far below street level, so holes and the far edge fade into haze
    s = 25000
    me = bpy.data.meshes.new("ground")
    me.from_pydata([(-s, -s, -25), (s, -s, -25), (s, s, -25), (-s, s, -25)], [], [(0, 1, 2, 3)])
    me.materials.append(material("ground", shade, ""))
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("ground", me))
    setup_world(hg)
    setup_camera(camj)
    setup_render(camj["frames"])
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(CACHE, "scene.blend"), compress=False)
    print(f"BUILD parts={len(index)} saved", flush=True)


main()
