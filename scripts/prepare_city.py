"""Step 2: turn raw OSM JSON into clean, Blender-ready geometry (data/city.json).

For every building we output:
  rings   - footprint rings in local meters (first = outer, rest = courtyards)
  tris    - roof triangulation as index triples into the flattened ring verts
  h, minh - top and bottom height in meters
Roads are buffered from center lines into polygons and triangulated the same
way, so Blender only has to copy vertices/faces (no geometry logic in bpy).
"""
import json
import os
import re
import zlib

import shapely
from shapely.geometry import LineString, MultiPolygon, Polygon, box
from shapely.ops import unary_union

from common import DATA, Projector, bbox_from_config, load_config

# Approximate carriageway widths (meters) per OSM highway class.
ROAD_WIDTH = {
    "motorway": 18, "trunk": 16, "primary": 14, "secondary": 11,
    "tertiary": 9, "residential": 6, "unclassified": 6, "service": 4,
    "living_street": 5, "pedestrian": 5, "motorway_link": 8, "trunk_link": 8,
    "primary_link": 8, "secondary_link": 7,
}
NUM = re.compile(r"[-+]?\d*\.?\d+")


def parse_m(value):
    """Parse OSM length strings like '243', '243 m', '797 ft' to meters."""
    if not value:
        return None
    m = NUM.search(value.replace(",", "."))
    if not m:
        return None
    v = float(m.group())
    return v * 0.3048 if ("ft" in value or "'" in value) else v


def heights(tags, cfg, key):
    """Pick (top, bottom) height from tags with the fallback rules."""
    b = cfg["buildings"]
    h = parse_m(tags.get("height"))
    if h is None and tags.get("building:levels"):
        lv = parse_m(tags["building:levels"])
        if lv is not None:
            h = lv * b["meters_per_level"] + parse_m(tags.get("roof:levels", "0") or "0") * b["meters_per_level"]
    if h is None:
        # Untagged: fallback height with a stable +-30% jitter (hash of the
        # OSM id) so the skyline of small buildings isn't perfectly flat.
        j = (zlib.crc32(key.encode()) % 1000) / 1000.0
        h = b["fallback_height"] * (0.7 + 0.6 * j)
    minh = parse_m(tags.get("min_height"))
    if minh is None and tags.get("building:min_level"):
        minh = (parse_m(tags["building:min_level"]) or 0) * b["meters_per_level"]
    minh = minh or 0.0
    h = max(h, minh + b["min_height"])
    return h, minh


def ring_from_geom(geom, proj):
    return [proj(p["lat"], p["lon"]) for p in geom]


def relation_polygon(el, proj):
    """Assemble a multipolygon relation's member ways into shapely polygons."""
    outers, inners = [], []
    for m in el.get("members", []):
        if m.get("type") != "way" or "geometry" not in m:
            continue
        line = LineString(ring_from_geom(m["geometry"], proj))
        (inners if m.get("role") == "inner" else outers).append(line)
    # Member ways may be split into pieces; polygonize stitches them.
    outer = unary_union(list(shapely.polygonize(outers).geoms))
    if inners:
        outer = outer.difference(unary_union(list(shapely.polygonize(inners).geoms)))
    return outer


def polygons(geom):
    if isinstance(geom, Polygon):
        return [geom]
    if isinstance(geom, MultiPolygon):
        return list(geom.geoms)
    if hasattr(geom, "geoms"):
        return [g for sub in geom.geoms for g in polygons(sub)]
    return []


def triangulate(poly):
    """Constrained Delaunay triangulation -> (rings, triangle index triples).

    Each ring is stored without the closing duplicate point. Triangles come back
    from shapely as coordinates, so we map them back to vertex indices.
    """
    poly = shapely.set_precision(poly, 0.01)
    if poly.is_empty or poly.area < 1.0:
        return None
    poly = shapely.geometry.polygon.orient(poly, 1.0)    # CCW outer, CW holes
    rings = [list(poly.exterior.coords)[:-1]] + [list(r.coords)[:-1] for r in poly.interiors]
    index = {}
    for r in rings:
        for p in r:
            index.setdefault((round(p[0], 2), round(p[1], 2)), len(index))
    flat = list(index.keys())
    if len(flat) != sum(len(r) for r in rings):        # duplicate vertices -> skip holes
        rings = rings[:1]
        index = {(round(x, 2), round(y, 2)): i for i, (x, y) in enumerate(rings[0])}
        flat = list(index.keys())
        if len(flat) != len(rings[0]):
            return None
    tris = []
    for t in shapely.constrained_delaunay_triangles(poly).geoms:
        c = list(t.exterior.coords)[:3]
        try:
            tris.append([index[(round(x, 2), round(y, 2))] for x, y in c])
        except KeyError:
            continue
    rings = [[(round(x, 2), round(y, 2)) for x, y in r] for r in rings]
    return rings, tris


def main():
    cfg = load_config()
    bbox = bbox_from_config(cfg)
    proj = Projector(bbox)
    x0, y0 = proj(bbox[0], bbox[1])
    x1, y1 = proj(bbox[2], bbox[3])
    clip = box(x0, y0, x1, y1)
    with open(os.path.join(DATA, "raw_osm.json")) as f:
        elements = json.load(f)["elements"]

    outlines, parts, roads, green, water = [], [], [], [], []
    for el in elements:
        tags = el.get("tags", {})
        try:
            if el["type"] == "relation":
                geom = relation_polygon(el, proj)
            elif "geometry" in el:
                pts = ring_from_geom(el["geometry"], proj)
                closed = len(pts) >= 4 and pts[0] == pts[-1]
                if "highway" in tags and not tags.get("area") == "yes":
                    if tags["highway"] in ROAD_WIDTH and tags.get("tunnel") != "yes" and not tags.get("layer", "0").startswith("-"):
                        roads.append(LineString(pts).buffer(ROAD_WIDTH[tags["highway"]] / 2, cap_style="flat"))
                    continue
                if not closed:
                    continue
                geom = Polygon(pts)
            else:
                continue
        except Exception:
            continue
        geom = shapely.make_valid(geom).intersection(clip)
        if geom.is_empty:
            continue
        key = f"{el['type']}{el['id']}"
        if "building:part" in tags:
            parts.append((geom, tags, key))
        elif "building" in tags:
            outlines.append((geom, tags, key))
        elif tags.get("natural") == "water":
            water.append(geom)
        else:
            green.append(geom)

    # Simple 3D Buildings convention: if an outline contains building:parts,
    # the parts describe the 3D shape and the outline itself is not drawn.
    part_tree = shapely.STRtree([p[0].representative_point() for p in parts]) if parts else None
    solids = list(parts)
    for geom, tags, key in outlines:
        if part_tree is not None and len(part_tree.query(geom, predicate="contains")):
            continue
        solids.append((geom, tags, key))

    buildings = []
    for geom, tags, key in solids:
        h, minh = heights(tags, cfg, key)
        for poly in polygons(geom.simplify(0.3)):
            t = triangulate(poly)
            if t:
                buildings.append({"rings": t[0], "tris": t[1], "h": round(h, 2),
                                  "minh": round(minh, 2), "id": key})

    def flat_layer(geoms):
        out = []
        for poly in polygons(unary_union(geoms).intersection(clip).simplify(0.5)):
            t = triangulate(poly)
            if t:
                out.append({"rings": t[0], "tris": t[1]})
        return out

    city = {"name": cfg["area"]["name"], "bbox": bbox, "extent": [x0, y0, x1, y1],
            "buildings": buildings, "roads": flat_layer(roads),
            "green": flat_layer(green), "water": flat_layer(water)}
    with open(os.path.join(DATA, "city.json"), "w") as f:
        json.dump(city, f, separators=(",", ":"))

    hs = sorted(b["h"] for b in buildings)
    print(f"buildings={len(buildings)} (outlines={len(outlines)} parts={len(parts)}) "
          f"roads={len(city['roads'])} green={len(city['green'])} water={len(city['water'])}")
    print(f"height median={hs[len(hs)//2]:.1f} p95={hs[int(len(hs)*.95)]:.1f} max={hs[-1]:.1f}")
    print("tallest:", sorted(((b['h'], b['id']) for b in buildings), reverse=True)[:5])


if __name__ == "__main__":
    main()
