# Search plane: Parquet for DuckDB-WASM

Drone View can find a substation, a line, an REPD project or a place by name or postcode. It can also give the nearest substation at a given voltage, or the projects inside a 5 x 5 km square. To do this, the page runs DuckDB-WASM over partitioned Parquet files kept in `data/search/`. This is the search plane. Nothing in it is used for drawing. GridAtlas's rule applies: search and drawing are separate data planes. So the page loads DuckDB-WASM and these files only when a person searches, and never with the first picture.

## Layout

```
data/search/current.json                     the generation in use (going to another one, or back, changes only this file)
data/search/<generation>/manifest.json       the index: datasets, row and byte counts, the SHA-256 of each dataset manifest
data/search/<generation>/<dataset>/manifest.json   sources (repository, commit, path, date, licence, SHA-256), columns, files
                                                   (path, partition, rows, bytes, SHA-256), counts and notes
substations/voltage_class=<c>/part-0.parquet  one row per substation and voltage class (400, 275, 220, 132, 66, 33, below_20, unknown)
lines/voltage_class=<c>/part-0.parquet        one row per mapped run, with its mapped vertices, bounding box and length
repd/tile=<lat>_<lon>/part-0.parquet          one row per REPD reference, in 1-degree tiles
repd/lookup.parquet                           name and postcode keys with their tile: a search reads this, then only the tiles named
places/kind=<kind>/part-0.parquet             airports, railway stations, data centres, power plants, industrial sites; towns and
                                              postcode units once the places workflow has built them from OS Open Names
```

Generation 202612070200 holds 4.8 MB of Parquet in 93 files, against this plane's 300 MB budget line.

| dataset | rows | files | bytes | source | licence |
|---|---|---|---|---|---|
| substations | 8,782 (5,800 substations) | 7 | 315,609 | GridAtlas atlas-v9 `grid_substations.geojson` | ODbL 1.0 |
| lines | 14,565 runs | 5 | 2,487,699 | GridAtlas atlas-v9 `grid_{400,275,220,132,66}kv.geojson` | ODbL 1.0 |
| repd | 11,329 projects | 76 | 1,606,279 | GridAtlas's REPD Parquet (DESNZ REPD Q3 2026) | OGL v3.0 |
| places | 10,702 | 5 | 368,364 | GridAtlas atlas-v9 airports, railways, data centres, power plants, industrial offtakers | ODbL 1.0 |

## Rules the data keep
- Unknown is never zero. A substation with no voltage tag is in class `unknown`. An REPD capacity of 0 or blank is NULL, with `capacity_stated` false. That applies to 1,126 projects in this generation.
- A substation appears in every class it carries. Bicker Fen 400/132 kV is in both class 400 and class 132, so looking for the nearest 132 kV site never hides it behind its top voltage. 220 kV is its own class, not 275 kV.
- Nothing is merged by name. Cleve Hill's solar project (REPD 6502) and its battery (REPD 7856) share a point and a name, and they are two rows.
- An REPD operator is kept only where the register published it as `REPD_AS_PUBLISHED`. An applicant may be a private person.
- Locations are the sources' own points, not surveys. Proximity never establishes identity. Every distance is a straight-line estimate, never a route.
- Illustrative public data, not live.

## Build
```
python3 -m pip install duckdb==1.1.3        # the DuckDB core inside DuckDB-WASM 1.29.0
python3 search/build/build_search_plane.py --generation <yyyymmddhhmm> --gridatlas <Ventusltd/gridatlas checkout> --out data/search
```
The builder uses one engine, pinned, on one thread, with rows in a total order. Two builds of the same inputs give identical bytes (checked for 202612070200). Files are ZSTD-compressed with sorted rows, and each one is read back and its row count checked. The builder refuses to write into a generation folder that already exists. Towns and postcode units come from OS Open Names. Ordnance Survey's download was not reachable from the machine that built this generation, so `.github/workflows/search-plane-places.yml` builds them in GitHub Actions as a new generation.

## Query
`src/search/search-plane.mjs`: `loadManifests` reads `current.json` and refuses to open a dataset manifest whose SHA-256 differs from the index. `createSearchPlane({ query, manifests })` then gives four calls: `findByName`, `findByPostcode`, `nearestByVoltage` and `projectsInBox`. `openDuckDBWasm` starts one DuckDB-WASM per page, using the GridAtlas broker pattern under its own key, `__DRONE_VIEW_DUCKDB__`. Anything a person types reaches DuckDB only as a bound parameter.

## The search page
`search/index.html` with `search/search-page.mjs` is a small, phone-first page. It searches by name or postcode, finds the nearest substations by voltage, and lists projects in a 5 x 5 km square around a point (`#at=lat,lon`). The engine and the Parquet load on the first search. How the plane is to be served, and how Drone View will call it, is in `docs/SEARCH-PLANE-SERVING.md`; GitHub Pages is the owner's call.

## Tests
`npm test` runs three groups:
- The data and queries, on DuckDB 1.1.3 through @duckdb/node-api: SHA-256, bytes and rows of every file, licences and sources, and the four queries at Cleve Hill, Beauly, Bicker Fen and Thorpe Marsh.
- The DuckDB-WASM adapter and the module's SQL, on real DuckDB-WASM 1.29.0.
- The size guard.
One thing is not yet proven: DuckDB-WASM reading these files through its parquet extension. That extension comes from extensions.duckdb.org, which the build machine cannot reach. A browser run of the page's search proves it.

## Attribution
- Substations, lines and places: © OpenStreetMap contributors, ODbL 1.0, via GridAtlas atlas-v9. The Parquet files are a derived database under ODbL 1.0.
- REPD: contains public sector information licensed under the Open Government Licence v3.0 (DESNZ, Renewable Energy Planning Database).
- OS Open Names, once built: contains OS data © Crown copyright and database right; Royal Mail data © Royal Mail copyright and database right; National Statistics data © Crown copyright and database right.
