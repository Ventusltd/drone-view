# Site imagery in Drone View: dated satellite and flood views of 5 x 5 km boxes

V2-S1 (VR-2), 7 December 2026. This folder holds the products of data-grid-gb's `site-imagery/` pipeline (Neural Link
SAT-1; owner addenda 63, 64 and 68) for Drone View's dated views: the newest clear Sentinel-2 picture of a site's box, one
about a year earlier, a change picture, Sentinel-1 radar with a standing-water estimate, and Environment Agency flood zones.
**Nothing here is live**, and nothing here replaces a view Drone View already has: these are additional views.

## The honest frame (carried by every manifest)
- **Measured**: Copernicus Sentinel-2 true colour (10 m: rows, compounds and tracks show as patterns, not panels) and
  Sentinel-1 radar backscatter, each with its capture date.
- **Derived, not a classification**: the change picture, a simple NDVI difference between two dated scenes. Seasons,
  harvests, tides and thin haze change it too; a fall is not proof of construction.
- **An estimate**: radar water. Calm water shows dark, but so do smooth surfaces and radar shadow.
- **Planning context, not an event**: EA flood zones. The warnings and levels file is a snapshot "as of" its run time.
- **Not stored**: Esri World Imagery and Wayback. Their views are shown from Esri at view time; no Esri bytes are here.
- "Newer than the basemap" only when the Sentinel capture date is later than the newest Esri capture in the box.

## Rules (from AGENTS.md, made specific)
- Every generation is a dated folder, immutable once merged. What Drone View reads is named by `current.json` only.
- A generation is imported only by `tools/site_imagery_import.py`, which refuses anything that does not verify (see its
  header): data-grid-gb's own rules, the Copernicus line with the right year on every Sentinel view, capture dates that
  match the scene ids and the titles, tiles only inside the box, no Esri bytes, index.json naming each manifest's SHA-256.
- The site folders are byte-for-byte copies, so each `<site>/manifest.json` keeps the SHA-256 data-grid-gb gave it.
- Labels: each view's title carries its capture date; the credit line is "Contains modified Copernicus Sentinel data
  <year>" for Sentinel views, the EA's for flood zones.

## Layout
```
imagery/
  current.json                                    pointer: the generation and sites Drone View reads, and on-screen caveats
  sites/<YYYYMMDDHHMM>-<data-grid-gb run>/        one data-grid-gb site-imagery run
      import.json  index.json  run-report.json
      <site-id>/manifest.json                     data-grid-gb.site-imagery.v1: box, scenes checked, views, SHA-256 of every file
      <site-id>/s2/s2-<date>.png                  true colour on the box's BNG grid (500 x 500, 10 m), alpha 0 = no data
      <site-id>/s2/change-<old>-<new>.png         NDVI difference: orange = fell, green = rose, transparent = little change
      <site-id>/tiles/s2-<date>/<z>/<x>/<y>.png   XYZ web-mercator tiles z11-z14 of the newest and earlier scenes, box only
      <site-id>/s1/radar-<date>.png               radar VV, grey -25 to 0 dB
      <site-id>/s1/water-estimate-<date>.png      radar-dark cells (VV < -18 dB), an estimate
      <site-id>/flood/flood-zones.geojson         EA Flood Zones 2 and 3 clipped to the box (England)
      <site-id>/flood/flood-snapshot.json         EA warnings and levels as of the run; not live
```

## Budget (site imagery line of docs/BUDGET.md: 50 MB)
| Product | Measured or estimated | Allowance |
|---|---|---|
| Pilot boxes with z11-z14 tiles (Little Crow repd-6557, Cleve Hill repd-6502) | measured 6.0 and 6.2 MB (data-grid-gb run 47741748570) | 8 MB a site, 20 MB a generation |
| Later boxes someone opens | about 6 MB each with tiles, estimated from the pilots | the rest of the line |
National runs (1,726 boxes) are not stored here: they are Release generations in data-grid-gb with one picture per view.

## How data arrives (each step a pull request; the coordinator merges)
1. **This plan, the importer, its tests and the workflow** (no data).
2. **A generation**: Actions, then **site-imagery-import**, then **Run workflow** with the data-grid-gb run id. The workflow
   reads the run (it must be a successful `site-imagery` run), downloads its artifact `site-imagery-<run>`, checks the
   zip's SHA-256 against the artifact digest GitHub records, imports and verifies it, runs the size guard, and pushes
   branch `imagery/import-sites-<run>` for review. Never main; `current.json` is not changed.
3. **Going live**: one change to `current.json`, after Drone View's phone checks pass with the views drawn.
   - `generation`, `index` and `index_sha256` name one generation and its `index.json`; `sites` lists the sites Drone View
     may show from it (exactly the index's sites), or is `null` when nothing is published.
   - `sites.<id>.caveats` maps a view id to its caveat, from the by-eye check named in `checked`. A view listed there is
     shown only with that text on screen. Caveats are plain sentences, 320 characters at most, with no percentages.
   - `tests/imagery-current.test.mjs` refuses a pointer whose generation does not verify against its `import.json`, or
     whose sites or caveat views do not match the index and the manifests (checks, `npm test`, on every pull request).
   - Drone View's site is meant to read this pointer through cosmic's explore-code workflow, which copies the named
     generation to the site as `site-imagery/` beside `lidar/` at build time. That workflow step waits for the
     coordinator's push; until it lands, nothing on the site reads this pointer.
