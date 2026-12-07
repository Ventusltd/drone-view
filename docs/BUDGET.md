# Storage budget (owner: keep it below 1 GB)

| Area | Budget | Notes |
|---|---|---|
| Code (shell + cartridges) | 50 MB | modular JavaScript, tests |
| Search plane (Parquet for DuckDB-WASM) | 300 MB | substations, lines, REPD, places; partitioned, range-requested |
| Drawing tiles (lines, pylons) | 200 MB | browser-native formats with measured budgets |
| LiDAR (derived height tiles, pmtiles, hillshade) | 300 MB | pilot squares first (TR06 Cleve Hill); no raw point clouds |
| Headroom | 150 MB | never spent without a note here |

A size guard in CI refuses a pull request that would take the repository over these lines or add a file over 50 MB.
