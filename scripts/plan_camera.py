"""Step 3: plan a smooth, collision-free drone flight (data/camera.json).

Idea
 1. Find the skyscrapers (tallest buildings), sort them along the cluster's
    main axis (PCA), and put a waypoint in the *gap* between each consecutive
    pair, at about half the height of the shorter one. Because towers sit on
    both sides of the axis, the gap midpoints zig-zag: that's the "weave".
 2. Add a high approach point before the cluster and a climbing exit after it.
 3. Interpolate the waypoints with a Catmull-Rom spline (passes through every
    point, C1-continuous), sample it densely, then iterate
    "push away from nearby buildings" + "Laplacian smoothing" so the path keeps
    a safe clearance while staying smooth.
 4. Re-sample by arc length so the drone flies at constant speed with eased
    start/stop, compute a look-ahead target per frame (blending into a look-back
    at the towers at the end for a "reveal") and a small bank angle from the
    turn rate, like a real drone/plane.
"""
import json
import math
import os

import numpy as np
import shapely
from shapely.geometry import Point, Polygon

from common import DATA, load_config

CLEARANCE = 28.0        # meters kept between camera and any building wall
CLUSTER_R = 300.0       # radius (m) of the skyscraper cluster we fly through
MAX_TOWERS = 6          # more towers = longer path = faster drone
LOOK_DIST = 150.0       # camera aims this far ahead along the path (m)
MAX_PITCH = 22.0        # max downward camera pitch (degrees)
MAX_UP_PITCH = 4.0      # max upward camera pitch (degrees)


def catmull_rom(points, samples_per_seg=60):
    """Centripetal Catmull-Rom through all points (endpoints duplicated)."""
    P = np.vstack([points[0], points, points[-1]])
    out = []
    for i in range(1, len(P) - 2):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        t0 = 0.0
        t1 = t0 + max(np.linalg.norm(p1 - p0), 1e-3) ** 0.5
        t2 = t1 + max(np.linalg.norm(p2 - p1), 1e-3) ** 0.5
        t3 = t2 + max(np.linalg.norm(p3 - p2), 1e-3) ** 0.5
        for t in np.linspace(t1, t2, samples_per_seg, endpoint=False):
            a1 = (t1 - t) / (t1 - t0) * p0 + (t - t0) / (t1 - t0) * p1
            a2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
            a3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
            b1 = (t2 - t) / (t2 - t0) * a1 + (t - t0) / (t2 - t0) * a2
            b2 = (t3 - t) / (t3 - t1) * a2 + (t - t1) / (t3 - t1) * a3
            out.append((t2 - t) / (t2 - t1) * b1 + (t - t1) / (t2 - t1) * b2)
    out.append(points[-1])
    return np.array(out)


def resample(path, n):
    """n points equally spaced by arc length."""
    d = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(path, axis=0), axis=1))])
    s = np.linspace(0, d[-1], n)
    return np.stack([np.interp(s, d, path[:, k]) for k in range(3)], axis=1)


def main():
    cfg = load_config()
    cam = cfg["camera"]
    fps, dur = cfg["render"]["fps"], cfg["render"]["duration_s"]
    nframes = int(round(fps * dur))
    with open(os.path.join(DATA, "city.json")) as f:
        city = json.load(f)

    polys, hs = [], []
    for b in city["buildings"]:
        p = Polygon(b["rings"][0], b["rings"][1:])
        polys.append(p)
        hs.append(b["h"])
    hs = np.array(hs)
    tree = shapely.STRtree(polys)

    # --- 1. towers: tallest buildings, merged when parts of one tower ---------
    thresh = max(np.percentile(hs, 98), 80.0)
    towers = []
    for i in np.argsort(-hs):
        if hs[i] < thresh:
            break
        c = np.array(polys[i].centroid.coords[0])
        if all(np.linalg.norm(c - t[0]) > 40 for t in towers):
            towers.append((c, hs[i]))
    # Keep only the densest cluster: the tower with the most tall neighbours
    # within CLUSTER_R becomes the cluster center (a cheap density estimate).
    allC = np.array([t[0] for t in towers])
    counts = [(np.linalg.norm(allC - c, axis=1) < CLUSTER_R).sum() for c in allC]
    core = allC[int(np.argmax(counts))]
    towers = [t for t in towers if np.linalg.norm(t[0] - core) < CLUSTER_R][:MAX_TOWERS]
    C = np.array([t[0] for t in towers])
    H = np.array([t[1] for t in towers])
    center = C.mean(axis=0)
    # PCA: principal axis = eigenvector of the covariance with largest eigenvalue
    w, v = np.linalg.eigh(np.cov((C - center).T))
    axis = v[:, np.argmax(w)]
    if axis[1] < 0:                       # make the flight head roughly north
        axis = -axis
    lateral = np.array([-axis[1], axis[0]])
    order = np.argsort((C - center) @ axis)
    C, H = C[order], H[order]

    lo, hi = cam["min_alt"], cam["max_alt"]
    way = []
    t_first = (C[0] - center) @ axis
    t_last = (C[-1] - center) @ axis
    # approach: high, in front of the cluster, slightly off to one side
    way.append([*(center + axis * (t_first - 260) + lateral * 100), hi])
    way.append([*(center + axis * (t_first - 110) + lateral * 40), (hi + lo) / 2 + 30])
    for a in range(len(C) - 1):
        mid = (C[a] + C[a + 1]) / 2
        if np.linalg.norm(C[a] - C[a + 1]) < 60:   # too tight to fly through
            continue
        way.append([*mid, float(np.clip(0.5 * min(H[a], H[a + 1]), lo, hi))])
    # exit: climb and hook sideways so the final look-back frames the skyline
    way.append([*(center + axis * (t_last + 120) - lateral * 80), hi * 0.9])
    way.append([*(center + axis * (t_last + 220) - lateral * 220), hi * 1.15])
    way = np.array(way, dtype=float)

    # --- 3. spline + clearance relaxation ------------------------------------
    path = resample(catmull_rom(way), 600)
    for _ in range(400):
        moved = 0.0
        for k in range(1, len(path) - 1):
            p = path[k]
            pt = Point(p[0], p[1])
            for j in tree.query(pt.buffer(CLEARANCE)):
                if hs[j] + 12 < p[2]:                     # flying above it: fine
                    continue
                poly = polys[j]
                inside = poly.contains(pt)
                near = np.array(shapely.shortest_line(poly.exterior, pt).coords[0])
                vec = p[:2] - near
                dist = np.linalg.norm(vec)
                if dist < 1e-6:
                    continue
                if inside:                                   # push out through wall
                    vec, dist = -vec, -dist
                if dist < CLEARANCE:
                    path[k, :2] += vec / abs(dist) * (CLEARANCE - dist) * 0.5
                    moved = max(moved, CLEARANCE - dist)
        # Laplacian smoothing keeps curvature low after the pushes.
        path[1:-1] = 0.7 * path[1:-1] + 0.15 * (path[:-2] + path[2:])
        if moved < 0.5:
            break
    # Where the relaxation could not open enough horizontal room (tight
    # gaps), raise the flight line above the offending roof instead, then
    # smooth the altitude with a wide window so the climb looks deliberate.
    need = path[:, 2].copy()
    for k, p in enumerate(path):
        pt = Point(p[0], p[1])
        for j in tree.query(pt.buffer(CLEARANCE * 0.7)):
            if hs[j] + 12 >= p[2] and polys[j].distance(pt) < CLEARANCE * 0.7:
                need[k] = max(need[k], hs[j] + 20)
    win = 61
    pad = np.pad(need, win // 2, mode="edge")
    need = np.array([pad[k:k + win].max() for k in range(len(need))])   # dilate
    need = np.convolve(np.pad(need, win // 2, mode="edge"), np.ones(win) / win, mode="valid")
    path[:, 2] = np.maximum(np.maximum(path[:, 2], need), lo)

    # --- 4. timing: constant speed with eased start (2 s) and end (2 s) ------
    dense = resample(path, 4000)
    seg = np.linalg.norm(np.diff(dense, axis=0), axis=1)
    dist = np.concatenate([[0], np.cumsum(seg)])
    L = dist[-1]
    t = np.linspace(0, 1, nframes)
    ease = 2.0 / dur                                    # fraction of time easing
    # velocity profile: ramps 0->1 over 'ease', 1 in the middle, 1->0 at the end
    vel = np.clip(np.minimum(t, 1 - t) / ease, 0, 1)
    vel = 0.5 - 0.5 * np.cos(np.pi * vel) + 0.15       # never fully stop
    s = np.cumsum(vel)
    s = (s - s[0]) / (s[-1] - s[0]) * L
    pos = np.stack([np.interp(s, dist, dense[:, k]) for k in range(3)], axis=1)

    # Look-ahead target LOOK_DIST meters further along the path (distance-
    # based, so a slow eased start doesn't make the camera stare at its feet).
    # Past the end of the path we extrapolate along the final tangent.
    tangent = dense[-1] - dense[-40]
    tangent /= np.linalg.norm(tangent)
    tgt = np.empty_like(pos)
    for i in range(nframes):
        d = s[i] + LOOK_DIST
        if d <= L:
            tgt[i] = [np.interp(d, dist, dense[:, k]) for k in range(3)]
        else:
            tgt[i] = dense[-1] + tangent * (d - L)
    tgt[:, 2] -= 30                                     # look slightly down
    # final 40 %: blend the target into the skyline (look back = reveal)
    sky = np.array([*center, 0.45 * H.max()])
    b0 = int(nframes * 0.6)
    for i in range(b0, nframes):
        a = (i - b0) / (nframes - b0)
        a = a * a * (3 - 2 * a)                         # smoothstep
        tgt[i] = tgt[i] * (1 - a) + sky * a
    # Cap the pitch so the horizon / skyline stays in frame (no staring at
    # the ground or into empty sky while the path climbs).
    for i in range(nframes):
        v = tgt[i] - pos[i]
        horiz = np.linalg.norm(v[:2])
        tgt[i, 2] = np.clip(tgt[i, 2], pos[i, 2] - horiz * math.tan(math.radians(MAX_PITCH)),
                            pos[i, 2] + horiz * math.tan(math.radians(MAX_UP_PITCH)))
    # Smooth the target track (the clamps can introduce kinks); 1 s window.
    k = fps
    padded = np.pad(tgt, ((k // 2, k // 2), (0, 0)), mode="edge")
    tgt = np.stack([np.convolve(padded[:, j], np.ones(k) / k, mode="valid")[:nframes]
                    for j in range(3)], axis=1)

    # bank: roll proportional to heading change rate, smoothed
    head = np.unwrap(np.arctan2(np.gradient(pos[:, 1]), np.gradient(pos[:, 0])))
    turn = np.gradient(head) * fps                     # rad/s
    roll = np.clip(-turn * 0.25, -0.2, 0.2)
    roll = np.convolve(roll, np.ones(25) / 25, mode="same")

    # report the minimum clearance actually achieved (for the README / sanity)
    minclear = 1e9
    for p in pos:
        pt = Point(p[0], p[1])
        for j in tree.query(pt.buffer(60)):
            if hs[j] + 5 >= p[2]:
                minclear = min(minclear, polys[j].distance(pt))
    out = {"frames": nframes, "fps": fps, "lens_mm": cam["lens_mm"],
           "pos": pos.round(3).tolist(), "target": tgt.round(3).tolist(),
           "roll": roll.round(4).tolist(), "waypoints": way.round(2).tolist()}
    with open(os.path.join(DATA, "camera.json"), "w") as f:
        json.dump(out, f)
    print(f"towers={len(C)} waypoints={len(way)} path={L:.0f} m "
          f"avg_speed={L / dur:.1f} m/s min_clearance={minclear:.1f} m "
          f"alt={pos[:, 2].min():.0f}-{pos[:, 2].max():.0f} m")


if __name__ == "__main__":
    main()
