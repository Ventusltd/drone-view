# LiDAR in Drone View: the home for derived products (plan)

LIDAR-1, 7 December 2026. This folder holds **derived** LiDAR products that Drone View draws. Nothing is published here yet; this
page is the plan the first data pull requests must follow. The pipeline and its immutable manifests stay in
[data-grid-gb](https://github.com/Ventusltd/data-grid-gb) (`lidar-substations/`); the TR06 terrain tiles come from cosmic's
`lidar-tr06` workflow and Release.

**Estimated from LiDAR, not a survey.** Open airborne LiDAR gives heights and shapes at about 1 m. It does not show equipment
thinner than its point spacing, and a survey older than a site shows the ground before it was built.

## Rules (from AGENTS.md, made specific)
- Derived products only: height tiles, the class raster, tower heights, the footprint polygon and, where a viewer needs it,
  a simplified mesh. **Never raw point clouds** (LAZ/LAS), never raw WCS GeoTIFFs.
- Every generation is a dated folder, immutable once merged. What Drone View reads is named by `current.json` only;
  going live or back is one change to that file.
- Every generation carries `manifest.json`: source and product, licence and attribution per input, survey years (or
  "years vary" / "not known", never invented), the receipts (request, SHA-256 of the file and of the decoded cells, the
  Grid Explorer r5.mjs rule), the label, and the SHA-256 and bytes of **every** file in the folder.
- No data-grid-gb generation is copied here unless its manifest in data-grid-gb verifies; the copy here keeps the same
  manifest SHA-256.
- LiDAR heights (OGL v3, per source) and OpenStreetMap footprints (ODbL 1.0) stay in separate files and are credited apart.
- Unknown is never 0 m: no data is alpha 0 in every height raster.

## Layout
```
lidar/
  current.json                                   pointer: which generation of each product is live (nothing yet)
  manifest.schema.json                           the fields every generation manifest must have
  terrain/<square>/<YYYYMMDDHHMM>-<source run>/  Terrarium z14-z16 height tiles of the EA 1 m DTM, as pilot-lidar.js reads them:
      index.json  sources.json  manifest.json  <z>/<x>/<y>.png
  substations/<YYYYMMDDHHMM>-<source run>/       one folder per data-grid-gb build generation:
      index.json  run-report.json  manifest.json
      <site-id>/ height.png ground.png classes.png towers.json manifest.json   (+ mesh.glb only where a 3D viewer needs it)
```
Hillshade ("LiDAR relief") is not stored: Drone View computes it in the browser from the height tiles, once per tile
(pilot-lidar.js, layer `lidar-relief`). It is stored here only if a phone measurement shows the browser cannot afford it.

## Budget (LiDAR line of docs/BUDGET.md: 300 MB)
| Product | Measured or estimated | Allowance |
|---|---|---|
| TR06 terrain, z14-z16 PNG | measured 18,972,616 B, 983 tiles (cosmic run 47726047913) | 20 MB |
| More 10 km terrain squares (round the pilot and 400 kV sites) | about 19 MB each, estimated from TR06 | 130 MB (up to 6 squares) |
| Pilot substations (5 sites) | fixture 147 kB a site; real 150-700 kB estimated | 5 MB |
| 275 and 400 kV substations (about 400), rasters + towers.json, no mesh | 250-300 kB a site estimated | 120 MB |
| Headroom inside the LiDAR line | | 25 MB |
The PMTiles copy of a square (another 19 MB for TR06) is not stored alongside the PNG tree: one encoding per square, chosen
by what the reader uses. Every data pull request states its bytes against this table; a pull request that would pass a line
is refused.

## How data arrives (each step a pull request)
1. **This plan** (folder, pointer, schema; no data).
2. **TR06 terrain**: a workflow in this repository downloads `lidar-tr06-tiles.tar.gz` from cosmic's `lidar-tr06` Release,
   checks its SHA-256 against the Release's `index.json`, extracts only `lidar/` into `terrain/TR06/<gen>/`, writes the
   manifest, checks the budget and pushes a branch for review. No token beyond this repository's own is needed (public Release).
3. **Substation massing**: the same import from a data-grid-gb `lidar-substations` generation (its build job's snapshot
   branch or Release), after its own `verify` passes and its manifests are committed in data-grid-gb.
4. **Going live**: one change to `current.json`, after Drone View's phone checks (frame time at 390x844, WebKit and
   Chromium) pass with the generation in place.

## Who reads it
Drone View's pilot-lidar.js reads `index.json` of the terrain generation that `current.json` names (today it reads
`../../lidar/index.json` on the cosmic site; switching it to this repository's published path is a separate, reviewed change).
The engine (ENGINE-1, `grid-engine.mjs`) takes the substation rasters, the footprint polygon and `towers.json`, as
school/LIDAR-1-PROCEDURAL-SPEC.md describes.
