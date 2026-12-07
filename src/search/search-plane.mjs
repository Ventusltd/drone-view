// Drone View search plane: small DuckDB-WASM queries over the partitioned Parquet in data/search/<generation>/.
//
// Search only. Nothing here draws: GridAtlas's rule is that search and drawing are separate data planes (AGENTS.md), so
// the page loads this module, DuckDB-WASM and the Parquet only when a person searches, never with the first picture.
//
//   import { loadManifests, createSearchPlane, openDuckDBWasm } from './search-plane.mjs';
//   const m = await loadManifests(fetch, 'https://…/data/search/');          // current.json -> generation -> manifests,
//                                                                            // each dataset manifest checked by SHA-256
//   const { query } = await openDuckDBWasm(duckdb, bundles);                  // or any query(sql, params) -> rows
//   const s = createSearchPlane({ query, manifests: m });
//   await s.findByName('Cleve Hill');               // substations, REPD projects, places, lines whose name holds the words
//   await s.findByPostcode('ME13 9EE');             // REPD projects with that official postcode (and postcode units, when built)
//   await s.nearestByVoltage(52.93, -0.22, '132');  // the nearest substations that carry 132 kV, straight-line distance
//   await s.projectsInBox(51.34, 0.94);             // REPD projects in the 5 x 5 km square centred there
//
// Every distance is a straight-line estimate (R 6,378,137 m, as Drone View's PILOT.dist), not a route. A capacity the register
// does not state is null, never 0. A voltage that is not tagged is "unknown". Values a person types reach DuckDB only as
// bound parameters; the only text spliced into SQL is file addresses taken from the checked manifests.
// Lane DATA-1, Drone View swarm, 7 December 2026. Apache-2.0.

export const R_EARTH = 6378137;
export const VOLTAGE_CLASSES = ['400', '275', '220', '132', '66', '33', 'below_20', 'unknown'];

/** The search key of a name: the same rule as norm_name() in search/build/build_search_plane.py. */
export function normaliseName(s) {
  if (s == null) return null;
  const t = String(s).normalize('NFKD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/&/g, ' and ').replace(/[^a-z0-9]+/g, ' ').trim();
  return t || null;
}

/** 'me13 9ee' -> { full: 'ME139EE', outward: 'ME13' }; 'ME13' -> { full: null, outward: 'ME13' }; null when not postcode-shaped. */
export function normalisePostcode(s) {
  if (s == null) return null;
  const t = String(s).replace(/[^A-Za-z0-9]/g, '').toUpperCase();
  if (/^[A-Z]{1,2}[0-9][A-Z0-9]?[0-9][A-Z]{2}$/.test(t)) return { full: t, outward: t.slice(0, -3) };
  if (/^[A-Z]{1,2}[0-9][A-Z0-9]?$/.test(t)) return { full: null, outward: t };
  return null;
}

/** The voltage class of a kV value, as the builder files substations and lines. */
export function voltageClassOf(kv) {
  const v = +kv;
  if (!(v > 0)) return 'unknown';
  return v >= 350 ? '400' : v >= 250 ? '275' : v >= 200 ? '220' : v >= 100 ? '132' : v >= 50 ? '66' : v >= 20 ? '33' : 'below_20';
}

/** The square of side sideM metres centred on lat, lon (local flat approximation; fine at 5 km). */
export function boxAround(lat, lon, sideM = 5000) {
  const h = sideM / 2, dLat = h / 111320, dLon = h / (111320 * Math.cos(lat * Math.PI / 180));
  return { s: lat - dLat, n: lat + dLat, w: lon - dLon, e: lon + dLon };
}

/** The 1-degree REPD tiles ('<floor lat>_<floor lon>') a box touches. */
export function tilesForBox(b) {
  const out = [];
  for (let a = Math.floor(b.s); a <= Math.floor(b.n); a++) for (let o = Math.floor(b.w); o <= Math.floor(b.e); o++) out.push(`${a}_${o}`);
  return out;
}

const hex = buf => [...new Uint8Array(buf)].map(x => x.toString(16).padStart(2, '0')).join('');
async function sha256Hex(bytes) {
  const subtle = globalThis.crypto && globalThis.crypto.subtle;
  if (!subtle) throw new Error('no WebCrypto: the manifests cannot be checked, so the search plane does not open');
  return hex(await subtle.digest('SHA-256', bytes));
}

/** Reads <root>current.json, the generation's manifest.json and every dataset manifest; each dataset manifest must match the
 *  SHA-256 its index records (a changed or half-published generation does not open). Returns { generation, base, index, datasets }. */
export async function loadManifests(fetchFn, root, { generation } = {}) {
  const rootUrl = String(root).endsWith('/') ? String(root) : String(root) + '/';
  const get = async (url) => { const r = await fetchFn(url, { cache: 'no-cache' }); if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`); return new Uint8Array(await r.arrayBuffer()); };
  const gen = generation || JSON.parse(new TextDecoder().decode(await get(rootUrl + 'current.json'))).generation;
  if (!/^\d{12}$/.test(String(gen))) throw new Error(`current.json names no generation (${gen})`);
  const base = rootUrl + gen + '/';
  const index = JSON.parse(new TextDecoder().decode(await get(base + 'manifest.json')));
  if (index.generation !== gen) throw new Error(`manifest.json is generation ${index.generation}, not ${gen}`);
  const datasets = {};
  for (const d of index.datasets) {
    const bytes = await get(base + d.manifest);
    const h = await sha256Hex(bytes);
    if (h !== d.manifest_sha256) throw new Error(`${d.manifest}: SHA-256 ${h} is not the ${d.manifest_sha256} the index records`);
    datasets[d.name] = JSON.parse(new TextDecoder().decode(bytes));
  }
  return { generation: gen, base, index, datasets };
}

const lit = s => "'" + String(s).replace(/'/g, "''") + "'";
const scan = (urls) => `read_parquet([${urls.map(lit).join(', ')}], hive_partitioning = false)`;
const lim = (n, max = 500) => { const v = Math.floor(+n); if (!(v >= 1)) throw new Error('limit must be 1 or more'); return Math.min(v, max); };   // an integer, spliced
const DIST = 'round(2 * 6378137 * asin(sqrt(pow(sin(radians(lat - ?) / 2), 2) + cos(radians(?)) * cos(radians(lat)) * pow(sin(radians(lon - ?) / 2), 2))), 1)';

/** SQL fragments, exported for the engine-compatibility test (tests/duckdb-wasm.test.mjs runs them on DuckDB-WASM's own core). */
export const SQL = { DIST, RANK: 'CASE WHEN name_norm = ? THEN 0 WHEN starts_with(name_norm, ?) THEN 1 ELSE 2 END', scan, lit };

/** The search functions over one generation. query(sql, params) runs one statement with bound parameters and returns plain rows. */
export function createSearchPlane({ query, manifests }) {
  if (typeof query !== 'function') throw new Error('createSearchPlane needs query(sql, params)');
  const { base, datasets } = manifests;
  const files = (name, pick = () => true) => {
    const d = datasets[name]; if (!d) return [];
    return d.files.filter(f => f.role !== 'lookup' && pick(f.partition || {})).map(f => base + name + '/' + f.path);
  };
  const lookup = name => { const f = (datasets[name] && datasets[name].files || []).find(x => x.role === 'lookup'); return f ? base + name + '/' + f.path : null; };
  const rank = SQL.RANK;

  async function findByName(text, { limit = 10 } = {}) {
    const q = normaliseName(text);
    if (!q || q.length < 2) return { query: q, substations: [], projects: [], places: [], lines: [], note: 'Type at least two letters.' };
    const like = '%' + q + '%', out = { query: q };
    const subs = files('substations');
    out.substations = subs.length ? await query(
      `SELECT sub_id, first(name) AS name, first(operator) AS operator, first(voltage_tag) AS voltage_tag, first(voltages_kv) AS voltages_kv,
              list(DISTINCT voltage_class ORDER BY voltage_class) AS voltage_classes, first(lat) AS lat, first(lon) AS lon, min(${rank}) AS r
         FROM ${scan(subs)} WHERE name_norm LIKE ? GROUP BY sub_id ORDER BY r, length(first(name_norm)), first(name), sub_id LIMIT ${lim(limit)}`, [q, q, like]) : [];
    const lk = lookup('repd');
    if (lk) {
      const hit = await query(`SELECT repd_ref, tile FROM ${scan([lk])} WHERE name_norm LIKE ? ORDER BY ${rank}, length(name_norm), repd_ref LIMIT ${lim(limit)}`, [like, q, q]);
      out.projects = await projectsByRef(hit);
    } else out.projects = [];
    const pl = files('places', p => p.kind !== 'postcode');
    out.places = pl.length ? await query(`SELECT place_id, name, kind, subtype, operator, area, lat, lon FROM ${scan(pl)} WHERE name_norm LIKE ?
                                           ORDER BY ${rank}, length(name_norm), name, place_id LIMIT ${lim(limit)}`, [like, q, q]) : [];
    const ln = files('lines');
    out.lines = ln.length ? await query(
      `SELECT name, voltage_class, count(*) AS runs, round(sum(length_m)) AS length_m, min(min_lat) AS min_lat, max(max_lat) AS max_lat,
              min(min_lon) AS min_lon, max(max_lon) AS max_lon, min(${rank}) AS r
         FROM ${scan(ln)} WHERE name_norm LIKE ? GROUP BY name, voltage_class ORDER BY r, name, voltage_class LIMIT ${lim(limit)}`, [q, q, like]) : [];
    return out;
  }

  async function projectsByRef(hits) {
    if (!hits.length) return [];
    const tiles = [...new Set(hits.map(h => h.tile))].sort(), urls = files('repd', p => tiles.includes(p.tile));
    const refs = hits.map(h => h.repd_ref);
    const rows = await query(`SELECT * EXCLUDE (name_norm, postcode_norm) FROM ${scan(urls)} WHERE repd_ref IN (${refs.map(lit).join(', ')})`, []);   // refs from the lookup file, not typed
    const at = new Map(refs.map((r, i) => [r, i]));
    return rows.sort((a, b) => at.get(a.repd_ref) - at.get(b.repd_ref));
  }

  async function findByPostcode(text, { limit = 50 } = {}) {
    const pc = normalisePostcode(text);
    if (!pc) return { postcode: null, projects: [], places: [], note: 'Not shaped like a UK postcode.' };
    const out = { postcode: pc };
    const lk = lookup('repd');
    const hit = !lk ? [] : pc.full
      ? await query(`SELECT repd_ref, tile FROM ${scan([lk])} WHERE postcode_norm = ? ORDER BY repd_ref LIMIT ${lim(limit)}`, [pc.full])
      : await query(`SELECT repd_ref, tile FROM ${scan([lk])} WHERE postcode_norm IS NOT NULL AND left(postcode_norm, length(postcode_norm) - 3) = ? ORDER BY postcode_norm, repd_ref LIMIT ${lim(limit)}`, [pc.outward]);
    out.projects = await projectsByRef(hit);
    const units = files('places', p => p.kind === 'postcode');
    out.places = !units.length ? [] : pc.full
      ? await query(`SELECT place_id, name, kind, area, lat, lon FROM ${scan(units)} WHERE postcode_norm = ? LIMIT ${lim(limit)}`, [pc.full])
      : await query(`SELECT place_id, name, kind, area, lat, lon FROM ${scan(units)} WHERE left(postcode_norm, length(postcode_norm) - 3) = ? ORDER BY postcode_norm LIMIT ${lim(limit)}`, [pc.outward]);
    if (!units.length) out.note = 'Postcode units are not in this generation: only the REPD register\'s own postcodes are searched. This is not the same as no such postcode.';
    return out;
  }

  async function nearestByVoltage(lat, lon, voltageClass, { n = 3, maxM = null } = {}) {
    const c = VOLTAGE_CLASSES.includes(String(voltageClass)) ? String(voltageClass) : voltageClassOf(voltageClass);
    const urls = files('substations', p => p.voltage_class === c);
    if (!urls.length) return { voltage_class: c, substations: [], note: `No ${c} kV partition in this generation.` };
    const rows = await query(`SELECT sub_id, name, operator, voltage_tag, voltages_kv, lat, lon, ${DIST} AS distance_m FROM ${scan(urls)}
                               ${maxM ? `WHERE ${DIST} <= ?` : ''} ORDER BY distance_m, sub_id LIMIT ${lim(n)}`,
                             maxM ? [+lat, +lat, +lon, +lat, +lat, +lon, +maxM] : [+lat, +lat, +lon]);
    return { voltage_class: c, substations: rows, note: 'Straight-line estimate, not a route.' };
  }

  async function projectsInBox(lat, lon, { sideM = 5000 } = {}) {
    const box = boxAround(+lat, +lon, sideM), tiles = tilesForBox(box);
    const urls = files('repd', p => tiles.includes(p.tile));
    if (!urls.length) return { box, tiles, projects: [], note: 'No REPD project in this square (register loaded).' };
    const projects = await query(`SELECT * EXCLUDE (name_norm, postcode_norm), ${DIST} AS distance_m FROM ${scan(urls)}
                                   WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? ORDER BY distance_m, repd_ref`,
                                 [+lat, +lat, +lon, box.s, box.n, box.w, box.e]);
    return { box, tiles, projects, note: projects.length ? 'Distances are straight-line estimates from the centre.' : 'No REPD project in this square (register loaded).' };
  }

  return { findByName, findByPostcode, nearestByVoltage, projectsInBox, files };
}

/** query(sql, params) over a DuckDB-WASM AsyncDuckDBConnection: a prepared statement per call, rows as plain objects. */
export function duckdbWasmQuery(conn) {
  return async (sql, params = []) => {
    const st = await conn.prepare(sql);
    try {
      const t = await st.query(...params);
      return t.toArray().map(r => plain(r.toJSON ? r.toJSON() : r));
    } finally { await st.close(); }
  };
}
// Arrow values to plain JS: BigInt to Number where safe, Arrow vectors to arrays
function plain(o) {
  const out = {};
  for (const [k, v] of Object.entries(o)) out[k] = conv(v);
  return out;
}
function conv(v) {
  if (typeof v === 'bigint') return Number(v);
  if (v && typeof v === 'object' && typeof v.toArray === 'function') return Array.from(v.toArray(), conv);
  if (Array.isArray(v)) return v.map(conv);
  return v;
}

/** Starts DuckDB-WASM in a worker (one per page: the GridAtlas broker key, so another module asking gets the same one).
 *  duckdb is the @duckdb/duckdb-wasm module; bundles as for duckdb.selectBundle (self-hosted first, as Explore Code does). */
export async function openDuckDBWasm(duckdb, bundles, { key = '__DRONE_VIEW_DUCKDB__' } = {}) {
  const held = globalThis[key];
  if (held) return held.promise;
  const promise = (async () => {
    const b = await duckdb.selectBundle(bundles);
    // a worker from another origin (jsDelivr) cannot be started directly: start it from a same-origin blob that imports it
    // (Explore Code's search.html and GridAtlas's broker do the same)
    const here = globalThis.location && globalThis.location.origin;
    const blob = here && !String(b.mainWorker).startsWith(here) ? URL.createObjectURL(new Blob([`importScripts(${JSON.stringify(b.mainWorker)});`], { type: 'text/javascript' })) : null;
    const db = new duckdb.AsyncDuckDB(new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING), new Worker(blob || b.mainWorker));
    try { await db.instantiate(b.mainModule, b.pthreadWorker); } finally { if (blob) URL.revokeObjectURL(blob); }
    const conn = await db.connect();
    return { db, conn, query: duckdbWasmQuery(conn) };
  })();
  globalThis[key] = { promise };
  promise.catch(() => { if (globalThis[key] && globalThis[key].promise === promise) delete globalThis[key]; });   // a failed start is not kept
  return promise;
}
