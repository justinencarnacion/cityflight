"""Shared helpers: config loading, paths and the lat/lon -> meters projection.

Used by the plain-Python scripts (venv) *and* by the Blender scripts, so this
file must only use the standard library.
"""
import math
import os
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
FRAMES = os.path.join(ROOT, "frames")
LOGS = os.path.join(ROOT, "logs")


def load_config(path=None):
    with open(path or os.path.join(ROOT, "config.toml"), "rb") as f:
        return tomllib.load(f)


def bbox_from_config(cfg):
    """Return (south, west, north, east) in degrees."""
    a = cfg["area"]
    if a.get("bbox") and len(a["bbox"]) == 4:
        return tuple(a["bbox"])
    half = a["size_m"] / 2
    dlat = half / 110_574.0                                   # meters per degree latitude
    dlon = half / (111_320.0 * math.cos(math.radians(a["center_lat"])))
    return (a["center_lat"] - dlat, a["center_lon"] - dlon,
            a["center_lat"] + dlat, a["center_lon"] + dlon)


class Projector:
    """Equirectangular projection around the bbox center.

    Over 1-2 km the Earth is flat to within millimeters, so a local
    "east = x, north = y" meter grid is accurate enough and much simpler
    than a full UTM projection.
    """

    def __init__(self, bbox):
        s, w, n, e = bbox
        self.lat0 = (s + n) / 2
        self.lon0 = (w + e) / 2
        self.kx = 111_320.0 * math.cos(math.radians(self.lat0))
        self.ky = 110_574.0

    def __call__(self, lat, lon):
        return ((lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky)
