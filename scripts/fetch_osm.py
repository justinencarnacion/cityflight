"""Step 1: download raw OpenStreetMap data for the configured area.

Queries the Overpass API for buildings, building parts, roads, parks and
water inside the bounding box and saves the JSON response untouched to
data/raw_osm.json. Processing happens in prepare_city.py, so you can tweak
processing without re-downloading.
"""
import json
import os
import sys
import time

import requests

from common import DATA, bbox_from_config, load_config

ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]


def build_query(bbox):
    b = ",".join(f"{v:.6f}" for v in bbox)          # Overpass wants S,W,N,E
    # "out geom" inlines node coordinates into every way / relation member,
    # so we don't have to resolve node ids ourselves.
    return f"""
[out:json][timeout:300];
(
  way["building"]({b});
  relation["building"]["type"="multipolygon"]({b});
  way["building:part"]({b});
  way["highway"]({b});
  way["leisure"="park"]({b});
  way["landuse"~"grass|forest"]({b});
  way["natural"="water"]({b});
);
out geom;
"""


def main():
    cfg = load_config()
    bbox = bbox_from_config(cfg)
    out = os.path.join(DATA, "raw_osm.json")
    if os.path.exists(out) and "--force" not in sys.argv:
        print(f"{out} exists, skipping download (use --force to refetch)")
        return
    os.makedirs(DATA, exist_ok=True)
    q = build_query(bbox)
    for url in ENDPOINTS:
        for attempt in range(3):
            try:
                print(f"querying {url} (attempt {attempt + 1})", flush=True)
                r = requests.post(url, data={"data": q}, timeout=360,
                                  headers={"User-Agent": "cityflight/1.0"})
                r.raise_for_status()
                data = r.json()
                with open(out, "w") as f:
                    json.dump(data, f)
                print(f"saved {len(data['elements'])} elements to {out}")
                return
            except Exception as e:                     # network / rate limit
                print(f"  failed: {e}", flush=True)
                time.sleep(10 * (attempt + 1))
    sys.exit("all Overpass endpoints failed")


if __name__ == "__main__":
    main()
