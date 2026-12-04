"""Step 1: camera path. Reuses the OSM planner (../scripts/plan_camera.py),
fed with the OSM building footprints shifted into this version's local frame."""
import json
import math
import os

from gcommon import CACHE, V1, config
import plan_camera
from common import Projector, bbox_from_config, load_config

cfg = config()
old = Projector(bbox_from_config(load_config()))
dx, dy = old(cfg["area"]["center_lat"], cfg["area"]["center_lon"])
with open(os.path.join(V1, "data", "city.json")) as f:
    city = json.load(f)
for b in city["buildings"]:
    b["rings"] = [[[x - dx, y - dy] for x, y in r] for r in b["rings"]]
os.makedirs(CACHE, exist_ok=True)
with open(os.path.join(CACHE, "city.json"), "w") as f:
    json.dump(city, f)
plan_camera.DATA = CACHE
plan_camera.CLEARANCE = cfg["camera"]["clearance"]
plan_camera.load_config = lambda: cfg
plan_camera.main()
