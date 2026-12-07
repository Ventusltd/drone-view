# Storage budget (owner: keep it below 1 GB)

| Area | Budget | Notes |
|---|---|---|
| Code (shell + cartridges) | 50 MB | modular JavaScript, tests |
| Search plane (Parquet for DuckDB-WASM) | 300 MB | substations, lines, REPD, places; partitioned, range-requested |
| Drawing tiles (lines, pylons) | 200 MB | browser-native formats with measured budgets |
| LiDAR (derived height tiles, pmtiles, hillshade) | 300 MB | pilot squares first (TR06 Cleve Hill); no raw point clouds |
| Site imagery (dated Sentinel-2 and Sentinel-1 views, EA flood zones) | 50 MB | 5 x 5 km boxes only; tiles for the pilot boxes (about 6 MB each); taken from headroom, see below |
| Headroom | 100 MB | never spent without a note here |

A size guard in CI refuses a pull request that would take the repository over these lines or add a file over 50 MB.

Headroom note (V2-S1, 7 Dec 2026): 50 MB of the 150 MB headroom became the site imagery line, for imagery/ (data-grid-gb
site-imagery generations, imported by the site-imagery-import workflow). The pilot boxes measured 6.0 and 6.2 MB each with
z11-z14 tiles (data-grid-gb runs 47737902154 and 47741748570). National runs stay out of this repository (Release
generations in data-grid-gb, one 500 x 500 picture per view); the total is still 1,000 MB.
