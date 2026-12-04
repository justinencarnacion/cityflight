"""Step 2: walk Google's 3D Tiles tree, pick a level of detail per tile that
fits the VRAM budget, download (with a disk cache) and convert the chosen tiles
to local East-North-Up meshes + JPEG textures under cache/.

The API key is only ever placed in the request; every message that could
contain it goes through redact().
"""
import hashlib
import heapq
import io
import json
import math
import os
import re
import struct
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urljoin, urlsplit

import DracoPy
import numpy as np
import requests
from PIL import Image

from gcommon import CACHE, LOGS, OUT, config

HOST = "https://tile.googleapis.com"
ROOT_PATH = "/v1/3dtiles/root.json"
SECRETS = os.path.expanduser("~/.config/cityflight/secrets.env")


def load_key():
    with open(SECRETS) as f:
        for line in f:
            m = re.match(r"\s*(?:export\s+)?GOOGLE_MAPS_API_KEY\s*=\s*(.+?)\s*$", line)
            if m:
                return m.group(1).strip("\"'")
    sys.exit("GOOGLE_MAPS_API_KEY not found in secrets.env")


KEY = load_key()


def redact(s):
    s = str(s).replace(KEY, "<KEY>")
    return re.sub(r"(key|session)=[^&\s'\"]+", r"\1=<redacted>", s)


def _hook(t, v, tb):
    import traceback
    sys.stderr.write(redact("".join(traceback.format_exception(t, v, tb))))


sys.excepthook = _hook
threading.excepthook = lambda a: _hook(a.exc_type, a.exc_value, a.exc_traceback)


class Client:
    def __init__(self, limit):
        self.limit, self.n, self.hits, self.bytes = limit, Counter(), 0, 0
        self.lock = threading.Lock()
        self.local = threading.local()
        self.session = None
        self.stopped = False

    def _http(self, path, params, kind):
        for attempt in range(4):
            with self.lock:
                if self.stopped or sum(self.n.values()) >= self.limit:
                    self.stopped = True
                    raise RuntimeError(f"HARD STOP: request limit {self.limit} reached")
                self.n[kind] += 1
            if not hasattr(self.local, "s"):
                self.local.s = requests.Session()
            try:
                r = self.local.s.get(HOST + path, params={**params, "key": KEY}, timeout=60)
            except requests.RequestException as e:
                err = redact(type(e).__name__)
            else:
                if r.status_code == 200:
                    with self.lock:
                        self.bytes += len(r.content)
                    return r.content
                err = f"HTTP {r.status_code} {redact(r.text[:300])}"
                if r.status_code in (400, 401, 403, 404):
                    break
            time.sleep(2 ** attempt)
        raise RuntimeError(redact(f"request failed ({kind}) {path[:60]}: {err}"))

    def root(self):
        """The one root request of this run; its child URIs carry the session."""
        data = json.loads(self._http(ROOT_PATH, {}, "root"))
        m = re.search(r"session=([^\"&]+)", json.dumps(data))
        if not m:
            raise RuntimeError("no session in root tileset")
        self.session = m.group(1)
        return data

    @staticmethod
    def cache_file(path):
        ext = os.path.splitext(path)[1] or ".bin"
        h = hashlib.sha1(path.encode()).hexdigest()
        return os.path.join(CACHE, "raw", h[:2], h + ext)

    def get(self, path):
        f = self.cache_file(path)
        if os.path.exists(f):
            with self.lock:
                self.hits += 1
            with open(f, "rb") as fh:
                return fh.read()
        data = self._http(path, {"session": self.session}, os.path.splitext(path)[1][1:])
        if path.endswith(".json"):          # never store session tokens
            data = re.sub(rb"\?session=[^\"&]+", b"", data)
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f + ".part", "wb") as fh:
            fh.write(data)
        os.replace(f + ".part", f)
        return data


# ---------------------------------------------------------------- geodesy ----
def enu_frame(lat, lon, h):
    a, f = 6378137.0, 1 / 298.257223563          # WGS84
    e2 = f * (2 - f)
    p, l = math.radians(lat), math.radians(lon)
    N = a / math.sqrt(1 - e2 * math.sin(p) ** 2)
    origin = np.array([(N + h) * math.cos(p) * math.cos(l),
                       (N + h) * math.cos(p) * math.sin(l),
                       (N * (1 - e2) + h) * math.sin(p)])
    R = np.array([[-math.sin(l), math.cos(l), 0],
                  [-math.sin(p) * math.cos(l), -math.sin(p) * math.sin(l), math.cos(p)],
                  [math.cos(p) * math.cos(l), math.cos(p) * math.sin(l), math.sin(p)]])
    return origin, R


class Node:
    def __init__(self, j, base, xform):
        if "transform" in j:
            xform = xform @ np.array(j["transform"], float).reshape(4, 4).T
        self.j, self.base, self.xform = j, base, xform
        self.ge = j["geometricError"]
        uri = (j.get("content") or {}).get("uri")
        self.path = urlsplit(urljoin(base, uri)).path if uri else None


class Selector:
    def __init__(self, cfg, client):
        self.c, self.cl = cfg, client
        a = cfg["area"]
        self.O, self.R = enu_frame(a["center_lat"], a["center_lon"], a["ground_ellipsoid_h"])
        with open(os.path.join(CACHE, "camera.json")) as f:
            cam = json.load(f)
        pos, tgt = np.array(cam["pos"])[::6], np.array(cam["target"])[::6]
        fwd = tgt - pos
        fwd /= np.linalg.norm(fwd, axis=1)[:, None]
        right = np.cross(fwd, [0, 0, 1])
        right /= np.linalg.norm(right, axis=1)[:, None]
        self.pos, self.basis = pos, (right, np.cross(right, fwd), fwd)
        self.focal = cfg["render"]["resolution_x"] * cam["lens_mm"] / 36.0
        # frustum half-angles with margin for banking and motion blur
        self.th = [math.radians(43), math.radians(31)]

    def metrics(self, node):
        """(screen-space error in px, distance, OBB radius) or None if culled."""
        bv = node.j["boundingVolume"]
        if "box" in bv:
            b = np.array(bv["box"], float)
            c, ax = b[:3], b[3:].reshape(3, 3)
        else:
            s = bv["sphere"]
            c, ax = np.array(s[:3], float), np.eye(3) * s[3]
        M = node.xform
        c = self.R @ (M[:3, :3] @ c + M[:3, 3] - self.O)
        ax = ax @ M[:3, :3].T @ self.R.T
        ln = np.linalg.norm(ax, axis=1)
        u = ax / np.maximum(ln, 1e-9)[:, None]

        def dist(p):
            return np.linalg.norm(np.maximum(np.abs((p - c) @ u.T) - ln, 0), axis=-1)

        if dist(np.zeros(3)) > self.c["tiles"]["outer_radius_m"]:
            return None
        rad = np.linalg.norm(ln)
        d = c - self.pos
        r, up, f = self.basis
        z = (d * f).sum(1)
        vis = z > -rad
        for axis, th in ((r, self.th[0]), (up, self.th[1])):
            vis &= np.abs((d * axis).sum(1)) * math.cos(th) - z * math.sin(th) < rad
        if not vis.any():
            return None
        dmin = float(dist(self.pos[vis]).min())
        sse = node.ge * self.focal / max(dmin, 60.0)
        half = self.c["area"]["size_m"] / 2
        if max(abs(c[0]), abs(c[1])) - rad > half:
            sse *= 0.6                      # surroundings matter less than the district
        return sse, dmin, float(np.sort(ln)[-2:].mean())

    def children(self, node):
        """Nearest renderable (glb) descendants below node, culled."""
        out = []
        stack = [Node(k, node.base, node.xform) for k in node.j.get("children", [])]
        if node.path and node.path.endswith(".json"):
            sub = json.loads(self.cl.get(node.path))
            stack.append(Node(sub["root"], node.path, node.xform))
        while stack:
            n = stack.pop()
            m = self.metrics(n)
            if m is None:
                continue
            if n.path and n.path.endswith(".glb"):
                out.append(self.leaf(n, m))
            else:
                stack.extend(self.children_nodes(n, out))
        return out

    def children_nodes(self, n, out):
        kids = [Node(k, n.base, n.xform) for k in n.j.get("children", [])]
        if n.path:                                   # external tileset (.json)
            sub = json.loads(self.cl.get(n.path))
            kids.append(Node(sub["root"], n.path, n.xform))
        return kids

    def leaf(self, node, m):
        """Download a tile and work out what it would cost in VRAM."""
        sse, d, half = m
        gltf, blob = parse_glb(self.cl.get(node.path))
        tris = sum(gltf["accessors"][p["indices"]]["count"] // 3
                   for me in gltf["meshes"] for p in me["primitives"])
        sizes = [Image.open(io.BytesIO(view(gltf, blob, im["bufferView"]))).size
                 for im in gltf.get("images", [])]
        px = sum(w * h for w, h in sizes)
        # halve textures while one texel stays smaller than ~0.8 screen pixel
        k, texel = 0, 2 * half / math.sqrt(max(px, 1))
        while (texel * 2 ** (k + 1) < 0.8 * max(d, 60) / self.focal
               and min((min(s) for s in sizes), default=0) >> (k + 1) >= 64):
            k += 1
        return {"node": node, "sse": sse, "tris": tris, "px": px >> (2 * k), "shift": k}

    def select(self):
        t = self.c["tiles"]
        root = self.cl.root()
        top = Node(root["root"], ROOT_PATH, np.eye(4))
        cut, heap, uid = {}, [], 0
        tris = px = 0

        def add(lf):
            nonlocal uid, tris, px
            uid += 1
            cut[uid] = lf
            tris += lf["tris"]
            px += lf["px"]
            n = lf["node"]
            if n.j.get("children") and lf["sse"] > t["min_sse_px"]:
                heapq.heappush(heap, (-lf["sse"], uid))

        for lf in self.children(top):
            add(lf)
        rejects, rounds = 0, 0
        with ThreadPoolExecutor(16) as pool:
            while heap and rejects < 400:
                batch = [heapq.heappop(heap)[1] for _ in range(min(32, len(heap)))]
                kids = pool.map(lambda i: self.children(cut[i]["node"]), batch)
                for i, ks in zip(batch, list(kids)):
                    old = cut[i]
                    nt = tris - old["tris"] + sum(k["tris"] for k in ks)
                    np_ = px - old["px"] + sum(k["px"] for k in ks)
                    if not ks or nt > t["max_triangles"] or np_ > t["max_texels"]:
                        rejects += 1
                        continue
                    del cut[i]
                    tris -= old["tris"]
                    px -= old["px"]
                    for k in ks:
                        add(k)
                rounds += 1
                if rounds % 20 == 0:
                    print(f"SELECT tiles={len(cut)} tris={tris/1e6:.2f}M texels={px/1e6:.0f}M "
                          f"next_sse={-heap[0][0] if heap else 0:.1f} "
                          f"requests={sum(self.cl.n.values())}", flush=True)
        left = max((-h[0] for h in heap), default=0)
        print(f"SELECT done tiles={len(cut)} tris={tris/1e6:.2f}M texels={px/1e6:.0f}M "
              f"unrefined_max_sse={left:.1f}", flush=True)
        return list(cut.values())


# ------------------------------------------------------------------- glTF ----
def parse_glb(data):
    jlen = struct.unpack_from("<I", data, 12)[0]
    gltf = json.loads(data[20:20 + jlen])
    return gltf, memoryview(data)[20 + jlen + 8:]


def view(gltf, blob, i):
    v = gltf["bufferViews"][i]
    o = v.get("byteOffset", 0)
    return bytes(blob[o:o + v["byteLength"]])


def accessor(gltf, blob, i):
    a = gltf["accessors"][i]
    v = gltf["bufferViews"][a["bufferView"]]
    dt = {5121: np.uint8, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}[a["componentType"]]
    n = {"SCALAR": 1, "VEC2": 2, "VEC3": 3}[a["type"]]
    size = n * dt().itemsize
    stride = v.get("byteStride", size)
    o = v.get("byteOffset", 0) + a.get("byteOffset", 0)
    raw = np.frombuffer(blob, np.uint8, stride * (a["count"] - 1) + size, o)
    idx = np.arange(a["count"])[:, None] * stride + np.arange(size)
    return raw[idx].reshape(-1).view(dt).reshape(a["count"], n)


def node_matrix(n):
    if "matrix" in n:
        return np.array(n["matrix"], float).reshape(4, 4).T
    M = np.eye(4)
    x, y, z, w = n.get("rotation", [0, 0, 0, 1])
    rot = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                    [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                    [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    M[:3, :3] = rot * np.array(n.get("scale", [1, 1, 1]), float)
    M[:3, 3] = n.get("translation", [0, 0, 0])
    return M


def primitives(gltf, blob):
    """Yield (world-matrix, positions, uvs, triangles, image index)."""
    nodes = gltf["nodes"]
    stack = [(i, np.eye(4)) for i in gltf["scenes"][gltf.get("scene", 0)]["nodes"]]
    while stack:
        i, M = stack.pop()
        n = nodes[i]
        M = M @ node_matrix(n)
        stack.extend((k, M) for k in n.get("children", []))
        if "mesh" not in n:
            continue
        for p in gltf["meshes"][n["mesh"]]["primitives"]:
            tex = (gltf["materials"][p["material"]].get("pbrMetallicRoughness", {})
                   .get("baseColorTexture"))
            img = gltf["textures"][tex["index"]]["source"] if tex else None
            d = p.get("extensions", {}).get("KHR_draco_mesh_compression")
            if d:
                m = DracoPy.decode(view(gltf, blob, d["bufferView"]))
                pos = np.asarray(m.points, float)
                faces = np.asarray(m.faces, np.int32).reshape(-1, 3)
                uid = d["attributes"].get("TEXCOORD_0")
                uv = (np.asarray(m.get_attribute_by_unique_id(uid)["data"])
                      if uid is not None else np.zeros((len(pos), 2)))
                a = p["attributes"].get("TEXCOORD_0")
            else:
                pos = accessor(gltf, blob, p["attributes"]["POSITION"]).astype(float)
                faces = accessor(gltf, blob, p["indices"]).reshape(-1, 3).astype(np.int32)
                a = p["attributes"].get("TEXCOORD_0")
                uv = accessor(gltf, blob, a) if a is not None else np.zeros((len(pos), 2))
            if a is not None and gltf["accessors"][a].get("normalized"):
                uv = uv / np.iinfo(uv.dtype).max
            yield M, pos, np.array(uv, np.float32), faces, img


def convert(sel, leaves):
    mesh_dir, tex_dir = os.path.join(CACHE, "mesh"), os.path.join(CACHE, "tex")
    os.makedirs(mesh_dir, exist_ok=True)
    os.makedirs(tex_dir, exist_ok=True)
    credits, parts, ground = Counter(), [], []
    for t, lf in enumerate(leaves):
        node = lf["node"]
        with open(sel.cl.cache_file(node.path), "rb") as f:
            gltf, blob = parse_glb(f.read())
        for s in gltf["asset"].get("copyright", "").split(";"):
            if s.strip():
                credits[s.strip()] += 1
        for j, (M, pos, uv, faces, img) in enumerate(primitives(gltf, blob)):
            w = pos @ M[:3, :3].T + M[:3, 3]
            ecef = np.stack([w[:, 0], -w[:, 2], w[:, 1]], 1)        # glTF y-up -> z-up
            ecef = ecef @ node.xform[:3, :3].T + node.xform[:3, 3]
            local = (ecef - sel.O) @ sel.R.T                        # ECEF -> ENU (float64)
            name = f"{t:05d}_{j}"
            tex = ""
            if img is not None:
                im = Image.open(io.BytesIO(view(gltf, blob, gltf["images"][img]["bufferView"])))
                im = im.convert("RGB")
                if lf["shift"]:
                    im = im.resize((max(im.width >> lf["shift"], 1),
                                    max(im.height >> lf["shift"], 1)), Image.LANCZOS)
                tex = os.path.join(tex_dir, name + ".jpg")
                im.save(tex, quality=95)
            parts.append((name, local.astype(np.float32), uv, faces, tex))
            near = (np.abs(local[:, :2]) < 500).all(1)
            if near.any() and node.ge < 40:
                ground.append(local[near, 2])
    if not parts:
        raise RuntimeError("no geometry selected")
    z0 = float(np.percentile(np.concatenate(ground), 8)) if ground else 0.0
    index = []
    for name, v, uv, faces, tex in parts:
        v[:, 2] -= z0
        f = os.path.join(mesh_dir, name + ".npz")
        np.savez(f, v=v, uv=uv, f=faces)
        index.append({"mesh": f, "tex": tex})
    with open(os.path.join(CACHE, "index.json"), "w") as f:
        json.dump(index, f)
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "attribution.txt"), "w") as f:
        f.write("; ".join(s for s, _ in credits.most_common()) + "\n")
    print(f"CONVERT parts={len(parts)} ground_offset={z0:+.1f} m credits={len(credits)}", flush=True)
    check_clearance(sel.c, [p[1] for p in parts])


def check_clearance(cfg, verts):
    """Raise the camera wherever the real mesh comes closer than the OSM model said."""
    path = os.path.join(CACHE, "camera.json")
    with open(path) as f:
        cam = json.load(f)
    pos, tgt = np.array(cam["pos"]), np.array(cam["target"])
    need_r = cfg["camera"]["mesh_clearance"]
    v = np.concatenate(verts)
    v = v[(v[:, 2] > pos[:, 2].min() - need_r) & (np.abs(v[:, :2]) < 900).all(1) & (v[:, 2] < 400)]
    need = pos[:, 2].copy()
    worst = 1e9
    for i, p in enumerate(pos):
        near = v[((v[:, :2] - p[:2]) ** 2).sum(1) < need_r ** 2]
        if len(near):
            d = np.linalg.norm(near - p, axis=1)
            worst = min(worst, float(d.min()))
            if d.min() < need_r:                     # only real 3D violations
                need[i] = max(need[i], near[d < need_r, 2].max() + need_r)
    lift = need - pos[:, 2]
    win = 97
    pad = np.pad(lift, win // 2, mode="edge")
    lift = np.array([pad[k:k + win].max() for k in range(len(lift))])
    lift = np.convolve(np.pad(lift, win // 2, mode="edge"), np.ones(win) / win, mode="valid")
    pos[:, 2] += lift
    tgt[:, 2] += lift * 0.6
    cam["pos"], cam["target"] = pos.round(3).tolist(), tgt.round(3).tolist()
    with open(os.path.join(CACHE, "camera_final.json"), "w") as f:
        json.dump(cam, f)
    print(f"CLEARANCE mesh_min_before={worst:.1f} m max_lift={lift.max():.1f} m "
          f"alt={pos[:, 2].min():.0f}-{pos[:, 2].max():.0f} m", flush=True)


def main():
    cfg = config()
    if "--clearance-only" in sys.argv:               # offline: re-check the camera
        with open(os.path.join(CACHE, "index.json")) as f:
            check_clearance(cfg, [np.load(p["mesh"])["v"] for p in json.load(f)])
        return
    cl = Client(cfg["tiles"]["max_requests"])
    try:
        sel = Selector(cfg, cl)
        leaves = sel.select()
        convert(sel, leaves)
    finally:
        msg = (f"{time.strftime('%Y-%m-%dT%H:%M:%S')} requests={sum(cl.n.values())} "
               f"by_type={dict(cl.n)} cache_hits={cl.hits} downloaded_MB={cl.bytes/1e6:.0f}")
        print("API " + msg, flush=True)
        with open(os.path.join(LOGS, "requests.log"), "a") as f:
            f.write(msg + "\n")


if __name__ == "__main__":
    main()
