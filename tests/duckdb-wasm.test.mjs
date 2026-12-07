// The DuckDB-WASM side of src/search/search-plane.mjs, on real DuckDB-WASM 1.29.0 (its node build, no worker):
//   - duckdbWasmQuery binds parameters and returns plain rows (BigInt to Number, Arrow lists to arrays);
//   - the module's own SQL fragments (straight-line distance, name rank, ordered list aggregate, EXCLUDE) run on DuckDB-WASM's
//     core (1.1.1), the engine the page has, not only on the native 1.1.3 the Parquet tests use.
// Not here: read_parquet inside DuckDB-WASM, which needs its parquet extension fetched from extensions.duckdb.org; the build
// machine cannot reach it. That read is the page's to prove in a browser, over the same files (tests/search-plane.test.mjs proves
// the files and the queries on the same DuckDB core line).
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import path from 'node:path';
import { duckdbWasmQuery, SQL } from '../src/search/search-plane.mjs';

const require = createRequire(import.meta.url);
const duckdb = require('@duckdb/duckdb-wasm/dist/duckdb-node-blocking.cjs');
const dist = path.dirname(require.resolve('@duckdb/duckdb-wasm/dist/duckdb-node-blocking.cjs'));
const db = await duckdb.createDuckDB({
  mvp: { mainModule: path.join(dist, 'duckdb-mvp.wasm'), mainWorker: path.join(dist, 'duckdb-node-mvp.worker.cjs') },
  eh: { mainModule: path.join(dist, 'duckdb-eh.wasm'), mainWorker: path.join(dist, 'duckdb-node-eh.worker.cjs') }
}, new duckdb.VoidLogger(), duckdb.NODE_RUNTIME);
await db.instantiate(() => {});
const conn = db.connect();
const query = duckdbWasmQuery(conn);

test('DuckDB-WASM is the pinned version, and duckdbWasmQuery returns plain rows with bound parameters', async () => {
  const [{ v }] = await query('SELECT version() AS v');
  assert.equal(v, 'v1.1.1');
  const [r] = await query('SELECT ?::VARCHAR AS s, ?::DOUBLE AS d, [1, 2, 3] AS l, 42::BIGINT AS b, NULL::DOUBLE AS u', ["it's", 1.5]);
  assert.deepEqual(r, { s: "it's", d: 1.5, l: [1, 2, 3], b: 42, u: null });
});

test('the module\'s SQL runs on DuckDB-WASM\'s core: distance, rank, ordered list, EXCLUDE', async () => {
  await query(`CREATE TABLE subs AS SELECT * FROM (VALUES (1, 'bicker fen substation', 'Bicker Fen Substation', '400', 52.9314045, -0.2209349, 'x'),
    (1, 'bicker fen substation', 'Bicker Fen Substation', '132', 52.9314045, -0.2209349, 'x'),
    (2, 'bicker fen wind generation substation', 'Bicker Fen Wind Generation Substation', '33', 52.9370033, -0.2231734, 'y')) t(sub_id, name_norm, name, voltage_class, lat, lon, junk)`);
  const rows = await query(`SELECT sub_id, first(name) AS name, list(DISTINCT voltage_class ORDER BY voltage_class) AS classes, min(${SQL.RANK}) AS r,
      round(min(${SQL.DIST.replace(/^round\(|, 1\)$/g, '')}), 1) AS distance_m
    FROM subs WHERE name_norm LIKE ? GROUP BY sub_id ORDER BY r, distance_m`, ['bicker fen substation', 'bicker fen substation', 52.9314045, 52.9314045, -0.2209349, '%bicker fen%']);
  assert.deepEqual(rows.map(x => [x.sub_id, x.classes, x.r]), [[1, ['132', '400'], 0], [2, ['33'], 2]]);
  assert.equal(rows[0].distance_m, 0);
  assert.ok(Math.abs(rows[1].distance_m - 640.6) < 1, rows[1].distance_m);   // the spot card's 640 m north
  const [e] = await query('SELECT * EXCLUDE (junk, name_norm) FROM subs LIMIT 1');
  assert.deepEqual(Object.keys(e), ['sub_id', 'name', 'voltage_class', 'lat', 'lon']);
  const [pc] = await query("SELECT left(p, length(p) - 3) AS outward FROM (SELECT 'ME139EE' AS p)");
  assert.equal(pc.outward, 'ME13');
  assert.equal(SQL.lit("O'Neill"), "'O''Neill'");
});
