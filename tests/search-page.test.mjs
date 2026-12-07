// The search page's words, on real results from the search plane (search/search-page.mjs render functions; DuckDB 1.1.3 native).
// The page itself (DuckDB-WASM from jsDelivr in a browser) is not run here; its render path is.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DuckDBInstance } from '@duckdb/node-api';
import { loadManifests, createSearchPlane } from '../src/search/search-plane.mjs';
import { renderByName, renderByPostcode, renderNearest, renderBox, renderSources, distanceWords, kvWords, mwWords, esc, hashPoint } from '../search/search-page.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const fileFetch = async (p) => { try { const b = await readFile(p); return { ok: true, status: 200, arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) }; } catch (e) { return { ok: false, status: 404 }; } };
const conn = await (await DuckDBInstance.create(':memory:')).connect();
const js = v => (typeof v === 'bigint' ? Number(v) : v && Array.isArray(v.items) ? v.items.map(js) : v && typeof v === 'object' && /^DuckDB/.test(v.constructor && v.constructor.name) ? v.toString() : v);
async function query(sql, params = []) {
  const ps = await conn.prepare(sql);
  params.forEach((v, i) => { if (v == null) ps.bindNull(i + 1); else if (typeof v === 'number') ps.bindDouble(i + 1, v); else ps.bindVarchar(i + 1, String(v)); });
  return (await ps.runAndReadAll()).getRowObjects().map(o => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, js(v)])));
}
const M = await loadManifests(fileFetch, path.join(ROOT, 'data/search') + '/');
const S = createSearchPlane({ query, manifests: M });
const text = html => html.replace(/<[^>]+>/g, ' ').replace(/&amp;/g, '&').replace(/\s+/g, ' ');

test('the words: straight-line estimates, voltage and capacity not stated, never 0', () => {
  assert.equal(distanceWords(1234), '1.2 km (straight-line estimate)');
  assert.equal(distanceWords(12), 'here');
  assert.equal(distanceWords(null), 'distance unknown');
  assert.equal(kvWords([400, 132]), '400 / 132 kV'); assert.equal(kvWords([]), 'voltage not stated');
  assert.equal(mwWords(null), 'MW not stated'); assert.equal(mwWords(0), 'MW not stated'); assert.equal(mwWords(373), '373 MW');
  assert.equal(esc('<a href="x">'), '&lt;a href=&quot;x&quot;&gt;');
  assert.deepEqual(hashPoint('#at=51.338,0.9404'), [51.338, 0.9404]); assert.equal(hashPoint('#at=10,10'), null);
});

test('Cleve Hill by name: substations and both projects, each with its own size and status', async () => {
  const t = text(renderByName(await S.findByName('Cleve Hill')));
  assert.match(t, /Cleve Hill 400kV Substation 400 kV/);
  assert.match(t, /REPD 6502 · solar · 373 MW · Operational · ME13 9EE/);
  assert.match(t, /REPD 7856 · bess · 150 MW · Operational · ME13 9EE/);
  assert.doesNotMatch(t, /(^|[^\d.])0 MW/);
});

test('a postcode, the nearest 132 kV to Bicker Fen and the 5 km square at Cleve Hill read in plain words', async () => {
  const pc = text(renderByPostcode(await S.findByPostcode('me13 9ee')));
  assert.match(pc, /with postcode ME13 9EE/); assert.match(pc, /REPD 6502/); assert.match(pc, /not the same as no such postcode/);
  const nr = text(renderNearest(await S.nearestByVoltage(52.9314045, -0.2209349, '132', { n: 3 })));
  assert.match(nr, /Nearest substations carrying 132 kV/); assert.match(nr, /Bicker Fen Substation 400 \/ 132 kV · .* · here/); assert.match(nr, /Straight-line estimate, not a route/);
  const bx = text(renderBox(await S.projectsInBox(51.3381981, 0.9404896)));
  assert.match(bx, /in the 5 × 5 km square/); assert.match(bx, /REPD 7856/); assert.match(bx, /straight-line estimate\)/); assert.doesNotMatch(bx, /(^|[^\d.])0 MW/);
  const unnamed = text(renderNearest(await S.nearestByVoltage(53.5755438, -1.0894264, '275', { n: 1 })));
  assert.match(unnamed, /Substation \(unnamed in OpenStreetMap\) 275 kV/);
});

test('the sources line names the generation and every licence', () => {
  const t = text(renderSources(M));
  assert.match(t, new RegExp('Generation ' + M.generation));
  assert.match(t, /OpenStreetMap contributors \(ODbL 1\.0\)/); assert.match(t, /Open Government Licence v3\.0/);
});

test('the page loads nothing heavy by itself: no Parquet, no engine until the first search', async () => {
  const html = await readFile(path.join(ROOT, 'search/index.html'), 'utf8');
  assert.doesNotMatch(html, /\.parquet|duckdb-wasm/i, 'the HTML names neither the files nor the engine');
  const mod = await readFile(path.join(ROOT, 'search/search-page.mjs'), 'utf8');
  assert.match(mod, /async function open\(\)/); assert.match(mod, /await import\(`https:\/\/cdn\.jsdelivr\.net\/npm\/@duckdb\/duckdb-wasm@\$\{DUCKDB_VERSION\}\/\+esm`\)/);
});
