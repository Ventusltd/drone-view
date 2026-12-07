// Tests of the search plane (data/search/<generation>) and its query module (src/search/search-plane.mjs).
// Engine: DuckDB 1.1.3 through @duckdb/node-api, the same DuckDB core as DuckDB-WASM 1.29.0 (1.1.1) reads in the page; the
// DuckDB-WASM adapter itself is run against real DuckDB-WASM in tests/duckdb-wasm.test.mjs.
// Run: npm test   (node --test tests/)
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DuckDBInstance } from '@duckdb/node-api';
import { loadManifests, createSearchPlane, normaliseName, normalisePostcode, boxAround, tilesForBox, voltageClassOf } from '../src/search/search-plane.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const SEARCH = path.join(ROOT, 'data/search') + '/';
const fileFetch = async (p) => { try { const b = await readFile(p); return { ok: true, status: 200, arrayBuffer: async () => b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) }; } catch (e) { return { ok: false, status: 404 }; } };

const inst = await DuckDBInstance.create(':memory:');
const conn = await inst.connect();
function js(v) {
  if (typeof v === 'bigint') return Number(v);
  if (v && Array.isArray(v.items)) return v.items.map(js);
  if (v && typeof v === 'object' && v.constructor && /^DuckDB/.test(v.constructor.name)) return v.toString();
  return v;
}
async function query(sql, params = []) {
  const ps = await conn.prepare(sql);
  params.forEach((v, i) => {
    const k = i + 1;
    if (v === null || v === undefined) ps.bindNull(k);
    else if (typeof v === 'number') ps.bindDouble(k, v);
    else if (typeof v === 'boolean') ps.bindBoolean(k, v);
    else ps.bindVarchar(k, String(v));
  });
  const r = await ps.runAndReadAll();
  return r.getRowObjects().map(o => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, js(v)])));
}
const M = await loadManifests(fileFetch, SEARCH);
const S = createSearchPlane({ query, manifests: M });

test('every file a manifest lists exists, has its SHA-256, byte count and row count; nothing unlisted sits beside them', async () => {
  for (const [name, d] of Object.entries(M.datasets)) {
    for (const f of d.files) {
      const p = path.join(SEARCH, M.generation, name, f.path), b = await readFile(p);
      assert.equal(b.length, f.bytes, `${name}/${f.path} bytes`);
      assert.equal(createHash('sha256').update(b).digest('hex'), f.sha256, `${name}/${f.path} SHA-256`);
      const [{ n }] = await query(`SELECT count(*) AS n FROM read_parquet('${p}', hive_partitioning = false)`);
      assert.equal(n, f.rows, `${name}/${f.path} rows`);
      if (f.partition) for (const [k, v] of Object.entries(f.partition)) {
        const [{ bad }] = await query(`SELECT count(*) AS bad FROM read_parquet('${p}', hive_partitioning = false) WHERE "${k}" IS DISTINCT FROM ?`, [v]);
        assert.equal(bad, 0, `${name}/${f.path}: every row has ${k} = ${v}`);
      }
    }
  }
});

test('every dataset names its sources, licence, date and SHA-256, and the index pins each manifest', () => {
  assert.equal(M.index.generation, M.generation);
  for (const [name, d] of Object.entries(M.datasets)) {
    assert.ok(d.licence && d.attribution, `${name}: licence and attribution`);
    assert.ok(d.sources.length > 0, `${name}: sources`);
    for (const s of d.sources) {
      assert.ok(s.licence, `${name}: ${s.name} licence`);
      assert.match(String(s.sha256), /^[0-9a-f]{64}$/, `${name}: ${s.name} SHA-256`);
      assert.ok(s.date || s.generation || s.name === 'GridAtlas REPD manifest (pins the Parquet SHA-256)', `${name}: ${s.name} date`);
    }
    assert.ok(d.columns.length > 0 && d.files.length > 0);
  }
});

test('normalised names and postcodes match the builder\'s rule', async () => {
  assert.equal(normaliseName('  Bicker Fen Substation (400/132kV) '), 'bicker fen substation 400 132kv');
  assert.equal(normaliseName('Ynys Môn & Llŷn'), 'ynys mon and llyn');
  assert.equal(normaliseName('   '), null);
  assert.deepEqual(normalisePostcode('me13 9ee'), { full: 'ME139EE', outward: 'ME13' });
  assert.deepEqual(normalisePostcode('ME13'), { full: null, outward: 'ME13' });
  assert.equal(normalisePostcode('not a postcode'), null);
  assert.equal(voltageClassOf(220), '220'); assert.equal(voltageClassOf(0), 'unknown'); assert.equal(voltageClassOf(400), '400');
  // the stored keys are the builder's: a name read back normalises to its own key
  const rows = await query(`SELECT name, name_norm FROM read_parquet('${path.join(SEARCH, M.generation, 'places/kind=rail_station/part-0.parquet')}', hive_partitioning = false) LIMIT 400`);
  for (const r of rows) assert.equal(normaliseName(r.name), r.name_norm, r.name);
});

test('find by name: Cleve Hill gives its substations and both REPD projects at one point, never merged', async () => {
  const r = await S.findByName('cleve hill');
  assert.ok(r.substations.some(s => s.name === 'Cleve Hill 400kV Substation' && s.voltage_classes.includes('400')), JSON.stringify(r.substations));
  const refs = r.projects.map(p => p.repd_ref);
  assert.ok(refs.includes('6502') && refs.includes('7856'), 'solar 6502 and battery 7856 are two rows: ' + refs);
  const bess = r.projects.find(p => p.repd_ref === '7856');
  assert.equal(bess.capacity_mw, 150); assert.equal(bess.postcode, 'ME13 9EE'); assert.equal(bess.status, 'operational');
});

test('find by name: Beauly carries every voltage it has; a line is found by its name with its voltage', async () => {
  const r = await S.findByName('Beauly');
  const b = r.substations.find(s => s.name === 'Beauly Substation');
  assert.ok(b, JSON.stringify(r.substations.map(s => s.name)));
  assert.deepEqual(b.voltages_kv, [400, 275, 132, 33]);
  assert.deepEqual(b.voltage_classes, ['132', '275', '33', '400']);
  assert.ok(r.lines.some(l => l.name === 'Beauly-Denny Power Line' && l.voltage_class === '400'), JSON.stringify(r.lines));
  const none = await S.findByName('x');
  assert.match(none.note, /two letters/);
});

test('find by postcode: the full postcode and its outward code find the REPD projects; the place gap is said, not hidden', async () => {
  const full = await S.findByPostcode('me13 9ee');
  assert.deepEqual(full.projects.map(p => p.repd_ref).sort(), ['6502', '7856']);
  const out = await S.findByPostcode('ME13');
  assert.ok(out.projects.length >= 2 && out.projects.every(p => p.postcode.replace(' ', '').startsWith('ME13')), out.projects.map(p => p.postcode));
  if (!M.datasets.places.files.some(f => f.partition && f.partition.kind === 'postcode')) assert.match(full.note, /not the same as no such postcode/);
  assert.equal((await S.findByPostcode('hello')).postcode, null);
});

test('nearest by voltage reads one partition and finds a substation by every voltage it carries (Bicker Fen 400/132 kV for 132)', async () => {
  const bf = await S.nearestByVoltage(52.9314045, -0.2209349, '132', { n: 3 });
  assert.equal(bf.voltage_class, '132');
  assert.equal(bf.substations[0].name, 'Bicker Fen Substation');
  assert.ok(bf.substations[0].distance_m < 1, bf.substations[0].distance_m);
  assert.match(bf.note, /Straight-line estimate, not a route/);
  // from Thorpe Marsh 400 kV the nearest 275 kV site is unnamed in OpenStreetMap (431 m north-east): it stays unnamed (null),
  // never given a borrowed name; Thorpe Marsh 275 is next, 471 m west (checked with an independent haversine here)
  const tm = await S.nearestByVoltage(53.5755438, -1.0894264, 275);
  assert.equal(tm.substations[0].name, null);
  assert.ok(Math.abs(tm.substations[0].distance_m - 431) < 5, tm.substations[0].distance_m);
  assert.equal(tm.substations[1].name, 'Thorpe Marsh 275');
  const d = (la1, lo1, la2, lo2) => { const r = Math.PI / 180, a = Math.sin((la2 - la1) * r / 2) ** 2 + Math.cos(la1 * r) * Math.cos(la2 * r) * Math.sin((lo2 - lo1) * r / 2) ** 2; return 2 * 6378137 * Math.asin(Math.sqrt(a)); };
  assert.ok(Math.abs(tm.substations[1].distance_m - d(53.5755438, -1.0894264, 53.5754679, -1.0965654)) < 0.5, tm.substations[1].distance_m);
  assert.deepEqual(S.files('substations', p => p.voltage_class === '132').length, 1, 'one partition read');
  const unknown = await S.nearestByVoltage(53.5, -1.1, 'unknown');
  assert.ok(Array.isArray(unknown.substations));
});

test('projects in a 5 x 5 km box: the register\'s rows inside it, distances from the centre, unknown size null not 0', async () => {
  const r = await S.projectsInBox(51.3381981, 0.9404896);
  assert.deepEqual(r.tiles, ['51_0']);
  for (const p of r.projects) {
    assert.ok(p.lat >= r.box.s && p.lat <= r.box.n && p.lon >= r.box.w && p.lon <= r.box.e);
    assert.ok(p.capacity_mw === null ? p.capacity_stated === false : p.capacity_mw > 0, `${p.repd_ref}: ${p.capacity_mw}`);
  }
  assert.ok(['6502', '7856'].every(ref => r.projects.some(p => p.repd_ref === ref)));
  // the same count, read independently over every REPD file with the box in plain SQL
  const all = M.datasets.repd.files.filter(f => f.role !== 'lookup').map(f => `'${path.join(SEARCH, M.generation, 'repd', f.path)}'`).join(', ');
  const [{ n }] = await query(`SELECT count(*) AS n FROM read_parquet([${all}], hive_partitioning = false) WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?`, [r.box.s, r.box.n, r.box.w, r.box.e]);
  assert.equal(r.projects.length, n);
  const [{ zero }] = await query(`SELECT count(*) AS zero FROM read_parquet([${all}], hive_partitioning = false) WHERE capacity_mw = 0`);
  assert.equal(zero, 0, 'no project reads 0 MW');
  assert.equal(M.datasets.repd.counts.capacity_not_stated, (await query(`SELECT count(*) AS n FROM read_parquet([${all}], hive_partitioning = false) WHERE capacity_mw IS NULL`))[0].n);
  const corner = tilesForBox(boxAround(52.999, -1.001, 5000));
  assert.deepEqual(corner.sort(), ['52_-1', '52_-2', '53_-1', '53_-2'].sort());
});

test('an operator the register did not publish as such is not shown', async () => {
  const all = M.datasets.repd.files.filter(f => f.role !== 'lookup').map(f => `'${path.join(SEARCH, M.generation, 'repd', f.path)}'`).join(', ');
  const [{ shown }] = await query(`SELECT count(operator) AS shown FROM read_parquet([${all}], hive_partitioning = false)`);
  assert.ok(shown > 0 && shown < M.datasets.repd.rows, `${shown} of ${M.datasets.repd.rows}`);
  assert.ok(M.datasets.repd.counts.operator_withheld > 0);
});

test('a manifest that does not match its pinned SHA-256 does not open', async () => {
  const bad = async (p) => { const r = await fileFetch(p); if (!p.endsWith('substations/manifest.json')) return r; const b = new TextEncoder().encode('{"tampered": true}'); return { ok: true, status: 200, arrayBuffer: async () => b.buffer }; };
  await assert.rejects(loadManifests(bad, SEARCH), /SHA-256/);
});

test('the search plane fits its budget line (300 MB) with every file under 50 MB', async () => {
  let total = 0;
  for (const d of Object.values(M.datasets)) for (const f of d.files) { assert.ok(f.bytes < 50 * 1048576); total += f.bytes; }
  assert.ok(total < 300 * 1048576, `${total} bytes`);
  assert.equal((await stat(path.join(SEARCH, 'current.json'))).isFile(), true);
});
