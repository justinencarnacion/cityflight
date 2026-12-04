"""Paths and config for the google3d pipeline (stdlib only; Blender imports it too)."""
import os
import sys
import tomllib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
V1 = os.path.dirname(ROOT)                       # the OSM version we reuse code from
CACHE = os.path.join(ROOT, "cache")              # everything derived from Google data
LOGS = os.path.join(ROOT, "logs")
OUT = os.path.join(ROOT, "output")
sys.path.append(os.path.join(V1, "scripts"))


def config():
    with open(os.path.join(ROOT, "config.toml"), "rb") as f:
        return tomllib.load(f)
