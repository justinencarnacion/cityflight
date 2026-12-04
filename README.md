# cityflight — a dusk drone flight over Nishi-Shinjuku, from OpenStreetMap to MP4

![Preview frame](docs/preview.jpg)

A 30-second, 1280×720, 24 fps fly-through of Tokyo's Nishi-Shinjuku skyscraper
district, built from real OpenStreetMap (OSM) building data and rendered with
Blender Cycles on a 4 GB laptop GPU (GTX 1050 Ti), fully headless.

```
config.toml ──► fetch_osm.py ──► prepare_city.py ──► plan_camera.py ──► build_scene.py ──► render_frames.py ──► finish.sh
 (one file)     raw_osm.json     city.json           camera.json        scene.blend         frames/0001.png…     /tmp/cityflight.mp4
               (Overpass API)   (meters, triangles)  (720 poses)        (Blender)           (Cycles, CUDA)       (ffmpeg H.264)
```

**Second version:** [`google3d/`](google3d/README.md) flies the same district using
Google Photorealistic 3D Tiles.

## Quick start

```bash
./build.sh            # download OSM, process it, plan the camera, build scene.blend
./preview.sh          # first 2 s at 480p, 16 samples -> preview/preview.mp4  (~4 min)
./render.sh           # full render (resumable), then runs finish.sh automatically
```

The full render was started with:

```bash
tmux new-session -d -s cityflight -n render "cd ~/cityflight && ./render.sh; exec bash"
```

* Watch it: `tmux attach -t cityflight` (detach with `Ctrl-b d`)
* Progress / ETA: `grep ^FRAME ~/cityflight/logs/render.log | tail -n 3`
* Thermal pauses: `grep THERMAL ~/cityflight/logs/render.log`
* Temperatures (one line per minute): `tail ~/cityflight/logs/thermal.log`
* Frames done: `ls ~/cityflight/frames | wc -l` (720 total)
* When the last frame is done, `render.sh` runs `finish.sh`, which writes
  `output/cityflight.mp4` and copies it to **`/tmp/cityflight.mp4`** (mode 644).
* If the render is interrupted (crash, reboot, Ctrl-C), just run `./render.sh`
  again: frames that already exist are skipped.

## Layout

| Path | What it is |
|---|---|
| `config.toml` | The only file you edit: area, building height rules, render and camera settings, thermal limits |
| `env.sh` | Finds Blender, the venv Python and the ffmpeg binary (sourced by the shell scripts) |
| `build.sh`, `preview.sh`, `render.sh`, `finish.sh` | Pipeline entry points |
| `scripts/common.py` | Config loading, paths, lat/lon → meters projection (stdlib only, so Blender can import it) |
| `scripts/fetch_osm.py` | Step 1: Overpass API download |
| `scripts/prepare_city.py` | Step 2: OSM → clean polygons, heights, triangulated roofs/roads |
| `scripts/plan_camera.py` | Step 3: collision-free camera path, look targets, banking |
| `scripts/build_scene.py` | Step 4 (Blender): meshes, procedural materials, dusk lighting, camera keys |
| `scripts/render_frames.py` | Step 5 (Blender): resumable, thermal-aware frame loop |
| `scripts/thermal.py` | CPU/GPU temperature readers and the minute logger |
| `scripts/gpu_probe.py` | Lists Cycles devices and renders a tiny frame (used to check GPU support) |
| `tools/` | Blender 5.3.0 tarball install and `uv` (all user space, no sudo) |
| `data/`, `frames/`, `preview/`, `output/`, `logs/` | Generated |

## Environment set-up (user space, no sudo)

* **Python**: the system has Python 3.14 but no `python3-venv` package (that would
  need sudo), so I installed [`uv`](https://github.com/astral-sh/uv) into
  `tools/uv` and created `.venv` with it. Packages: `requests`, `shapely`
  (2.x: geometry and triangulation), `numpy` (pulled in by shapely), and `imageio-ffmpeg`.
* **ffmpeg**: not installed system-wide. `imageio-ffmpeg` ships a static ffmpeg
  binary inside the venv, so `finish.sh` encodes real H.264 with it.
* **Blender**: `download.blender.org` sits behind a Cloudflare bot check that
  blocks `curl`, so the official tarball came from an official mirror
  (`mirrors.ocf.berkeley.edu/blender/release/`) into `tools/`.

## Step 1: getting the data (`fetch_osm.py`)

OSM stores the world as **nodes** (points with lat/lon), **ways** (ordered lists
of nodes; a closed way is a polygon) and **relations** (groups of ways; a
`type=multipolygon` relation builds polygons with holes from several ways).
Anything can carry **tags** (`building=yes`, `height=243`, `building:levels=48`).

The [Overpass API](https://wiki.openstreetmap.org/wiki/Overpass_API) is a
read-only query service for OSM. We ask for every `building` way/relation,
every `building:part`, roads (`highway`), parks/grass and water inside the
bounding box, with `out geom;` so the coordinates come inline (no second lookup
of node ids). The response is saved untouched to `data/raw_osm.json` (about 4 MB, 7,026
elements for this area), so processing can be re-run offline.

## Step 2: from tags to 3D geometry (`prepare_city.py`)

1. **Projection.** Lat/lon are angles, and Blender needs meters. Over 1.5 km the Earth
   is effectively flat, so a local equirectangular projection is enough:
   `x = Δlon · 111,320 · cos(lat₀)`, `y = Δlat · 110,574`. (A degree of longitude
   shrinks toward the poles; that's the `cos`.)
2. **Heights.** In this order: `height` (parses `"243"`, `"243 m"`, `"800 ft"`) →
   `building:levels × 3.2 m` (+ `roof:levels`) → fallback **12 m ± 30 %**.
   The jitter is a hash of the OSM id, so it's random-looking but identical on
   every run. 1,950 of the 3,146 building ways here have no height info at all,
   so the fallback matters: a flat 12 m city floor would look artificial.
   `min_height` / `building:min_level` lift parts that float (sky bridges).
3. **Building parts.** Big towers are often mapped as an outline *plus* several
   `building:part`s with individual heights. Following the
   [Simple 3D Buildings](https://wiki.openstreetmap.org/wiki/Simple_3D_Buildings)
   convention, an outline that contains parts is dropped and the parts are drawn.
4. **Cleaning.** `make_valid` fixes self-intersecting polygons, everything is
   clipped to the square, and footprints are simplified by 0.3 m (fewer, cleaner walls).
5. **Triangulation.** A roof is a polygon, possibly with courtyards (holes).
   GPUs and Cycles want triangles, so `shapely.constrained_delaunay_triangles`
   splits each roof into triangles that respect the edges and holes. Roads
   are center lines, so each is *buffered* by half its width (14 m primary, 6 m
   residential, …), the buffers are unioned, and the result is triangulated the same way.

Result for this area: **3,347 solids** (median 12.8 m, 95th percentile 52.7 m,
tallest 243 m = Tokyo Metropolitan Government Building), written as compact JSON.

### How extrusion works (`build_scene.py`)

For a footprint ring `p₀ … pₙ₋₁`, each edge `pᵢ → pᵢ₊₁` becomes a wall quad
`(pᵢ, z₀) (pᵢ₊₁, z₀) (pᵢ₊₁, h) (pᵢ, h)`. Because outer rings are counter-clockwise
(and holes clockwise), the cross product of "along the edge" × "up" always points
*out of* the building, so all normals face the right way without any recalculation.
The precomputed roof triangles are placed at `z = h` and flipped if needed so
they face up. All 3,347 buildings are written into **one mesh** (about 29k faces,
89k vertices). Thousands of separate objects would make scene building and
Cycles' BVH (the ray-acceleration tree) much slower, while one mesh is fast and
uses only a few MB of VRAM.

Each wall gets UVs in *meters* (`u` = distance along the perimeter, `v` = height),
and each face gets a random per-building `bid` attribute. The shader uses those to:

* draw a window grid: `fract(u/3.6)` and `fract(v/3.4)` inside margins give a window rectangle per floor/bay;
* light a random 22 % of the windows, warm or cool white: White Noise hashed from `(floor(u), floor(v), bid)`;
* tint each building (concrete grey, beige, blue-grey glass) from `bid`.

No image textures at all, so VRAM stays tiny and nothing tiles visibly.

## Step 3: the camera path (`plan_camera.py`)

1. **Find the towers.** Take buildings above the 98th height percentile (≥ 80 m),
   merge parts closer than 40 m into one tower, then keep the densest cluster:
   the tower with the most tall neighbors within 300 m is the center, and the
   6 tallest towers around it are kept.
2. **Weave.** PCA (eigenvectors of the 2×2 covariance of the tower positions)
   gives the cluster's long axis. Sort the towers along it and put a waypoint
   in the **gap between each consecutive pair**, at about half the shorter tower's
   height. Towers sit on both sides of the axis, so these midpoints zig-zag
   and the drone threads between them. A high approach point goes in front and
   a climbing, sideways-hooking exit goes behind.
3. **Smooth curve.** A *centripetal Catmull-Rom spline* passes through every
   waypoint, has continuous tangents, and doesn't overshoot or loop at sharp
   corners the way a uniform one can.
4. **Keep clear of walls.** The spline is sampled at 600 points and relaxed iteratively:
   any point closer than 28 m to a wall of a building taller than the camera
   is pushed away from the nearest wall point, then Laplacian smoothing
   (`p ← 0.7p + 0.15(prev+next)`) removes the dents. Where a gap is too tight,
   the altitude is raised above the roof with a widened, smoothed bump.
   Final check: **minimum clearance 27.9 m**.
5. **Timing.** The path is re-sampled by **arc length**, so speed is constant
   (raw spline parameters are not uniform in distance), with cosine ease-in/out
   over the first and last 2 s. The path is 1.27 km, so the average speed is about 42 m/s.
   That's fast for a real drone, but it covers the cluster in 30 s.
6. **Where to look.** The camera aims at the point 150 m further along the path,
   30 m lower, so it looks into the turns like a pilot would. Pitch is clamped to
   [−22°, +4°] so the shot never stares at the ground or into empty sky while the
   path climbs. Over the last 40 % the target blends (smoothstep) toward the middle
   of the skyline, for a final look-back "reveal". The target track is
   box-filtered over 1 s to remove kinks.
7. **Banking.** Roll = −0.25 × turn rate (rad/s), clamped to ±0.2 rad and
   smoothed, like a drone leaning into curves.

In Blender every frame gets a location and rotation key with LINEAR
interpolation, so the planned path is reproduced exactly. The rotation is
`(target − pos).to_track_quat('-Z', 'Y')` with the roll applied about the view
axis. `to_euler(..., prev)` keeps consecutive Euler angles compatible, which avoids
360° flips that would otherwise smear motion blur.

## Lighting and look

* **Sun:** a sun lamp at azimuth 242°, elevation 4° (early-winter sunset direction in Tokyo),
  warm orange, 1.5° angular size for soft-edged long shadows.
* **Sky:** a hand-built gradient world (warm horizon → violet → deep-blue zenith,
  plus a glow around the sun direction), at strength 0.35 so the scene reads as dusk.
  A physical sky (Nishita) would also work but is harder to tune for "just after sunset".
* **Haze:** real volumetric fog is expensive on a 1050 Ti. Instead every material mixes toward a
  dusk haze color by `1 − exp(−distance/1800 m)`, using the Light Path node's
  Ray Length on camera rays only. It costs almost nothing, adds depth, and hides
  the edge of the data.
* **Accents:** lit windows (emission), red aviation lights on roofs above 150 m, and
  sparse warm specks on the ground outside the modeled square that read as distant city lights.
* **Color:** AgX view transform (Blender's default; it rolls off bright windows gracefully).

## Render settings and trade-offs

| Setting | Value | Why |
|---|---|---|
| Engine / device | Cycles, CUDA GPU | 4 GB is plenty: the scene used **637 MiB** VRAM |
| Resolution / fps / length | 1280×720, 24 fps, 720 frames | As requested |
| Samples | **20**, adaptive (threshold 0.03) | Fits the time budget; the denoiser cleans the rest |
| Denoiser | OpenImageDenoise | Best quality; runs on the CPU for Pascal (see below) |
| Bounces | 4 total, 2 diffuse, 2 glossy, 0 transmission | Exterior dusk scene: higher bounces add time, not visible light |
| Clamp indirect | 3.0 | Kills fireflies from glossy glass reflecting emissive windows |
| Motion blur | Camera only, shutter 0.4 | Cinematic smoothness at 42 m/s; nearly free |
| Persistent data | On | Keeps the BVH between frames inside one Blender process |

**Timing tests (full 1280×720, GPU):**

| Samples | Time / frame | 720 frames |
|---|---|---|
| 64 | ~24 s | ~4.8 h (over budget) |
| 24 | ~14.4 s | ~2.9 h |
| 20 (chosen) | ~11 s (measured, first frames of the real render) | ~2.2 h + thermal pauses |

Preview (854×480, 16 samples): 4.7 s/frame. Dusk scenes are forgiving: most of
the image is dark, and the emissive windows converge fast, so 20 samples plus
denoising looks clean.

### GPU vs CPU findings

* **Blender 5.3.0 (newest release) works on the Pascal GPU.** Pascal (sm_61)
  wasn't dropped: the tarball still ships an `sm_60` CUDA kernel (`kernel_sm_60.cubin`),
  and CUDA binaries are forward-compatible within a major architecture, so
  sm_61 runs it. `gpu_probe.py` lists the card under both CUDA and OptiX;
  `nvidia-smi` showed 100 % GPU utilization during test renders. No LTS fallback
  was needed and nothing fell back to CPU rendering.
* **The CPU is still busy (about 4–5 cores) during GPU renders.** Switching the
  denoiser between OIDN and OptiX changed nothing (both about 14.4 s/frame and about
  198 s CPU time per 3 frames). Limiting Blender to 2 threads (`-t 2`) cut CPU
  time by 55 % but made frames 35 % slower (19 s), without lowering the
  reported CPU package temperature (85 °C) much. So all threads are used, and the
  thermal guard handles hot spells.
* The CPU runs at about 78–85 °C during rendering, close to the 90 °C pause threshold, so
  expect occasional `THERMAL pause` lines in hot rooms. They only add time.

## Unattended-laptop safety

* `scripts/thermal.py` (started by `render.sh`) appends a line every minute to
  `logs/thermal.log`: CPU package temperature (`x86_pkg_temp` zone in
  `/sys/class/thermal`), GPU temperature, utilization and VRAM from `nvidia-smi`.
* Before every frame, `render_frames.py` checks the same sensors. If CPU > 90 °C
  or GPU > 85 °C, it logs `THERMAL pause` and sleeps 60 s until both are below the limits.
* **Resumable:** frames are written to `_tmp_NNNN.png` and renamed only when complete,
  so a crash never leaves a truncated frame counted as done. Re-running
  `render.sh` skips existing frames.

## Fly over another city

Edit `config.toml`:

```toml
[area]
name = "Midtown Manhattan"
center_lat = 40.7549
center_lon = -73.9840
size_m = 1500
bbox = []                 # or [south, west, north, east] to override

[render]
duration_s = 20
resolution_x = 1920
resolution_y = 1080
samples = 32
```

then:

```bash
./build.sh --force        # --force re-downloads OSM (otherwise data/raw_osm.json is reused)
./preview.sh              # check the first 2 s
rm -rf frames && ./render.sh
```

Things to know:

* Larger areas mean more buildings, which is fine for meshes, but Overpass may time out
  beyond about 5×5 km.
* The camera planner looks for a skyscraper cluster (≥ 80 m). In a low-rise city, lower
  `min_alt` in `[camera]` (the 80 m floor is in `plan_camera.py`), or adjust
  `CLUSTER_R`, `MAX_TOWERS` and `CLEARANCE` at the top of `plan_camera.py`.
  More towers means a longer path and a faster drone (it prints `path` and `avg_speed`).
* Window size, lit fraction and sun position are constants at the top of
  `build_scene.py`. For another hemisphere or season, change `SUN_AZIMUTH`.
* Re-time the samples after any change: render a few full-size frames with
  `blender -b scene.blend -P scripts/render_frames.py -- --out /tmp/t --frames 300-302`
  and multiply the steady-state time by the frame count.

## Simplifications and limitations

* Flat ground (no terrain), flat roofs (roof shapes are ignored), no trees or cars.
* Roads are merged into flat dark polygons. Elevated expressways (Shuto) sit on the ground,
  and tunnels / `layer<0` are dropped.
* Heights come from OSM's volunteer mapping. About 60 % of buildings here use the fallback
  height, but almost every tower has a real `height` tag.
* Map data © OpenStreetMap contributors, ODbL.
