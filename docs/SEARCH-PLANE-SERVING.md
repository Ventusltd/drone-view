# How the search plane is served, and how Drone View will call it

DATA-1, 7 December 2026, about 03:35Z. Turning on GitHub Pages for drone-view is the owner's call. This page lists what serving needs and gives the options; nothing below is switched on.

## What is served
| Path | What | Caching |
|---|---|---|
| `data/search/current.json` | the pointer: which generation is in use | never cached (`no-cache`); a change here is going live, or going back |
| `data/search/<generation>/**` | Parquet, dataset manifests, the index | immutable: never edited, safe to cache for ever |
| `search/index.html`, `search/search-page.mjs`, `src/search/search-plane.mjs` | the small search page and the query module | short cache; the page names no data file or engine itself |
| DuckDB-WASM 1.29.0 | the engine, from jsDelivr, pinned | jsDelivr's own caching |

## What serving needs
- **Range requests.** DuckDB-WASM reads a Parquet file's footer, then only the column chunks a query needs, by HTTP `Range`. A host that ignores `Range` still works, but sends whole files: each one is under 1 MB, and the largest dataset holds 2.5 MB.
- **No recompression.** The Parquet is already ZSTD. A host that gzips binary files on the fly can break ranges, so `application/octet-stream` must be served as it is.
- **CORS**, when another origin reads the files (Drone View's live site reading drone-view's data): `Access-Control-Allow-Origin: *`, exposing `Content-Range` and `Content-Length`.
- **The engine.** `duckdb-eh.wasm` is 35,659,694 bytes, or 7,093,207 bytes gzipped (measured from the npm package). GridAtlas measured 5.92 MB fetched on an iPhone 13 profile (atlas/cartridges/202609241251-streaming-parquet-bridge-v9-5.js). It loads on the first search only, never with the first picture. Vendoring it here would take 36 to 41 MB of the 50 MB code line, so this repository does not vendor it.

## Options
1. **GitHub Pages for drone-view (recommended; the owner's call).** The page and its data come from one origin, and every generation is served at its own address. Range and CORS behaviour are to be checked on the first deploy: `curl -I -H 'Range: bytes=0-99' <file>` should answer 206 with `Access-Control-Allow-Origin`. That has not been checked from this machine, which cannot reach the host.
2. **jsDelivr's GitHub CDN, pinned to a commit**: `https://cdn.jsdelivr.net/gh/Ventusltd/drone-view@<commit>/data/search/<generation>/…`. Immutable by commit and well cached, with CORS open. Its Range support and per-file limits are to be checked; every file here is under 1 MB. Good for trying the search from Drone View before Pages is decided.
3. **raw.githubusercontent.com**: not a CDN, and rate-limited. Not recommended.
4. **A copy inside cosmic's site**: rejected. It would give the data two homes, which goes against the GridAtlas way.

## The Drone View cartridge (plan; a later pull request in cosmic)
- `pilot-search.js`, loaded on demand through B14's loader (`pilot-need.js`, a `pilot-lazy` meta), so the first load (1,200,000-byte limit) does not change. It imports `search-plane.mjs` from the host above, pinned by commit.
- **Engine.** It starts the engine only when a person searches, and never before the first picture and the critical grid lines (GridAtlas prewarms after 400 kV). It uses one DuckDB-WASM per page, under the key `__DRONE_VIEW_DUCKDB__`, the same broker pattern as GridAtlas's.
- **Checks and time limits.** Manifests are checked by SHA-256 before any query (`loadManifests`). Each wait has its own 15 s timer (the Lightning lesson). A failure is said in words: "Search could not load. This is not the same as no result."
- **Results.** They go into Drone View's existing Find and SUBS rows, each with Fly here. A distance is a straight-line estimate. A voltage or capacity the source does not state is said as not stated.
- **Before it ships.** Bytes per query and the time to the first answer are measured at 390x844 in Chromium and WebKit. The first-load size is checked unchanged.

## The search page here
`search/index.html` is one phone-first page: a box for a name or postcode, plus a point (from `#at=lat,lon`, Drone View's address form) for the nearest substations by voltage and for the REPD projects in a 5 x 5 km square. The tests in `tests/search-page.test.mjs` check its words on real results. They check that the HTML names no data file and no engine: both load on the first search. It has not been run in a browser from this machine, because neither jsDelivr nor the DuckDB extensions host can be reached from here.
