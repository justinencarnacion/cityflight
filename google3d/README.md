# cityflight/google3d — Nishi-Shinjuku from Google Photorealistic 3D Tiles

A 30 s, 1280×720, 24 fps drone flight over about 1 km² of Nishi-Shinjuku, using
Google's photogrammetry (Map Tiles API) instead of OSM boxes, rendered headless
in Blender Cycles on a GTX 1050 Ti (4 GB).

```
OSM footprints ─► plan.py ─► fetch_tiles.py ──────────► build_scene.py ─► render_frames.py ─► finish.sh
 (../data)        camera     select LOD, download,       scene.blend       frames/*.png        grade + attribution
                             ECEF→ENU, mesh clearance                      (reused from ..)    /tmp/cityflight-google3d.mp4
```

## Run it

Needs the parent project's set-up (`../tools` Blender 5.3.0, `../.venv`) plus
`DracoPy` and `pillow` in that venv, and `GOOGLE_MAPS_API_KEY` in
`~/.config/cityflight/secrets.env`.

```bash
./build.sh      # camera + tiles (ONE root request) + scene
./preview.sh    # first 2 s at 480p, 8 samples -> preview/preview.mp4
tmux new-session -d -s g3d -n render "cd ~/cityflight/google3d && ./render.sh; exec bash"
```

* Progress / ETA: `grep ^FRAME logs/render.log | tail -n 3` (or `ls frames | wc -l`, 720 total)
* Status, pauses, finish: `grep -E "THERMAL|memory|wrote|FAIL|cache kept" logs/render.log`
* Temperatures, one line per minute: `tail logs/thermal.log`
* API request counts, one line per fetch run: `cat logs/requests.log`
* GPU or CPU: `cat output/render_device.txt`
* Interrupted? Run `./render.sh` again; existing frames are skipped.
* After success the tile cache is gone. To render again, run `./build.sh` (downloads
  again) and delete `frames/` first if anything about the scene changed.

## How 3D Tiles work

**Tileset tree.** The data is one global tree. A `root.json` lists tiles; each has a
bounding volume (here an oriented box: center plus three half-axis vectors), a
`geometricError`, optional `content` and optional `children`. Content is either a
`.glb` mesh (binary glTF with Draco-compressed geometry and a JPEG texture) or
another `.json` tileset that continues the tree. We start at the whole planet and
walk down only the branches that matter. Google's root response embeds a
`session` token that every later request has to carry.

**Levels of detail.** `geometricError` is roughly how many meters of detail you lose
by drawing this tile instead of its children. Refinement is *REPLACE*: children
substitute for the parent. Seen from distance `d` with focal length `f` (in pixels),
the loss on screen is the *screen-space error* `SSE = geometricError · f / d`.

**From Earth-centered coordinates to a local frame.** Tiles live in ECEF (WGS84):
origin at the Earth's center, Z through the north pole, values in millions of meters.
For an origin at latitude φ, longitude λ and height h we compute its ECEF position O
and the rotation whose rows are the local East, North and Up unit vectors:

```
E = (−sin λ,          cos λ,          0)
N = (−sin φ cos λ,   −sin φ sin λ,    cos φ)
U = ( cos φ cos λ,    cos φ sin λ,    sin φ)
p_local = [E; N; U] · (p_ecef − O)
```

Each vertex goes: glTF node transform → axis swap (glTF is Y-up:
`(x, y, z) → (x, −z, y)`) → tile transform, if any → ENU. This is done in **float64**,
and only the small local result is stored as float32. At ECEF magnitudes float32
steps are 0.25–0.5 m, which would visibly crack the mesh, so I parse the glb files
myself (Draco via `DracoPy`) instead of importing them into Blender at ECEF positions.
Heights are above the ellipsoid, not sea level, so the ground level is measured from
the mesh itself (8th percentile of central vertices: about 72 m ellipsoidal, which
becomes z = 0).

## Fitting 4 GB of VRAM

The camera path is planned first, so detail is spent only where it is seen.

1. Cull tiles farther than 3.5 km from the center, or outside the (widened) view
   frustum of every sampled camera pose. With flat shading nothing off-screen can
   affect the image (no shadows or bounce light).
2. Priority = SSE at the closest pose that sees the tile (distance floored at 60 m),
   × 0.6 outside the 1 km square.
3. Repeatedly replace the worst tile with its children, while the totals stay
   within **4.2 M triangles** and **340 M texels**, down to an SSE of 3 px.
4. Textures are halved while a texel would still be smaller than about 0.8 screen pixel.

Result of the real run:

| | |
|---|---|
| Selected tiles / mesh parts | 1,909 / 2,613 |
| Triangles | 4.20 M (the binding limit) |
| Texels | 175 M (about 0.7 GB uncompressed) |
| Worst remaining screen-space error | 6.4 px |
| Peak VRAM sampled during the 480p preview | 2.4 GB of 4 GB |
| Downloaded | 546 MB |

There is headroom, so `max_triangles` in `config.toml` could be raised somewhat.
If the GPU does run out of memory, `render.sh` continues on the CPU and records
that in `output/render_device.txt` and `logs/render.log`. All tests ran on the GPU.

## Camera

The OSM planner is reused (`plan.py` feeds it the OSM footprints shifted into the new
frame): waypoints in the gaps between the tallest towers, a centripetal Catmull-Rom
spline, push-away from walls (35 m here), constant speed with eased ends, and a final
look-back at the skyline. Altitude is **110–243 m**, about 1.33 km at about 44 m/s.
After download the path is checked against the real photogrammetry vertices and
lifted if anything is within 19 m in 3D; the closest approach was about 20 m, so no
lift was needed.

## Shading and look

* **Emission only.** The textures are photographs with sunlight and shadows already in
  them; re-lighting would double the shadows. No lamps, zero bounces, `Standard` view
  transform so texture colors come through as captured.
* **Haze:** a shader mix toward a horizon color by `1 − exp(−(d − 250 m)/3200 m)`.
  The color depends on view direction (warm toward the southwest, cool elsewhere) and
  is shared with the gradient sky, so distant city blends into the horizon. A large
  plane below the city catches holes and the far edge.
* **Grade:** a slight warm tint in the shader; contrast, saturation, warm highlights
  and a light vignette in ffmpeg. This is a warm late-afternoon look, not a relight:
  shadow directions are whatever Google captured.
* **Cycles:** 24 samples, adaptive, OpenImageDenoise (albedo + normal), camera motion
  blur 0.4. Samples here only anti-alias; there is no light transport noise.
* **Timing:** about 12 s per 720p frame in the 3-frame test → about 2.4 h for 720
  frames, inside the 3 h target. Thermal pauses (CPU > 90 °C, GPU > 85 °C) add to it.

## Cost safety and Google's terms

* The key is read at runtime from the secrets file, added only as a request parameter,
  and every error message and traceback passes through `redact()`. It is not in code,
  config, logs or git.
* One root tileset request per `fetch_tiles.py` run; its session is reused. Session
  tokens are stripped from cached JSON.
* Every downloaded tile is cached on disk, keyed by path without session or key.
* All HTTP attempts, retries included, are counted; the run **hard-stops at 20,000**.
  The real run made **6,563** requests (1 root, 2,192 JSON, 4,370 glb).
* Everything derived from tiles (downloads, meshes, textures, `.blend`) is in `cache/`,
  which is git-ignored. `finish.sh` deletes it only after the MP4 is verified to have
  all frames and is copied to `/tmp`. No rendered Google imagery is committed either.
* **Attribution** is burned into every frame, bottom right: "Google" plus the
  `asset.copyright` strings of the selected tiles, most frequent first. It is one
  combined line for the whole video rather than recomputed per frame. It is a text
  credit, not the Google logo; check Google's current Map Tiles API policies before
  publishing the video.

## Compared with the OSM version

| | OSM (`..`) | Google 3D Tiles (here) |
|---|---|---|
| Geometry | 3,347 extruded footprints, about 29k faces | 4.2 M photogrammetry triangles |
| Appearance | Procedural windows, invented | Real facades, roofs, trees, streets |
| Heights | Tags, about 60 % guessed | Measured |
| Lighting | Free to choose (dusk, lit windows) | Baked-in daylight; only grade and haze |
| Close up | Clean but plain | Melted edges, smeared glass, so the camera stays high |
| VRAM | about 0.6 GB | about 2.4 GB or more |
| Time per frame | about 11 s | about 12 s |
| Terrain | Flat | Real |
| Cost and licence | Free, ODbL, data may be kept | API key, billing quota, no persistent cache, attribution |
| Reproducible offline | Yes | No: must download again |

Reused unchanged: the Blender and venv install, `render_frames.py` (resume and
thermal pauses), `thermal.py`, and the camera planner.
