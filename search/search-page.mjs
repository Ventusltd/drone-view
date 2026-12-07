// Drone View search page: one small page over the search plane (data/search/), for a phone first.
// The engine (DuckDB-WASM 1.29.0, pinned, from jsDelivr) and the Parquet load only when a person searches, never with the
// page: search and drawing are separate data planes (GridAtlas AGENTS.md). Plain words: every distance is a straight-line
// estimate, a capacity or voltage the source does not state is said as not stated, never 0. Illustrative public data, not live.
// The render functions are pure and exported, so tests/search-page.test.mjs checks the words on real results in node.
// Lane DATA-1, Drone View swarm, 7 December 2026. Apache-2.0.
import { loadManifests, createSearchPlane, openDuckDBWasm, normalisePostcode, VOLTAGE_CLASSES } from '../src/search/search-plane.mjs';

export const DUCKDB_VERSION = '1.29.0';
export const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export function distanceWords(m) {
  if (m == null || !isFinite(m)) return 'distance unknown';
  const t = m < 1000 ? Math.max(10, Math.round(m / 10) * 10) + ' m' : (m < 10000 ? (m / 1000).toFixed(1) : Math.round(m / 1000)) + ' km';
  return m < 30 ? 'here' : t + ' (straight-line estimate)';
}
export function kvWords(list) {
  const v = (Array.isArray(list) ? list : []).filter(x => x > 0);
  return v.length ? v.map(x => +(+x).toFixed(1)).join(' / ') + ' kV' : 'voltage not stated';
}
export const mwWords = mw => (mw != null && isFinite(mw) && mw > 0 ? (+mw).toLocaleString('en-GB', { maximumFractionDigits: 1 }) + ' MW' : 'MW not stated');
const cap = s => (s ? String(s).charAt(0).toUpperCase() + String(s).slice(1) : '');
const at = (lat, lon) => (isFinite(lat) && isFinite(lon) ? `${(+lat).toFixed(5)}, ${(+lon).toFixed(5)}` : 'location not stated');
const li = (title, meta) => `<li><b>${esc(title)}</b><span>${esc(meta)}</span></li>`;
const section = (head, rows, none) => `<section><h2>${esc(head)}</h2>${rows.length ? `<ol>${rows.join('')}</ol>` : `<p class="dim">${esc(none)}</p>`}</section>`;

export function renderSubstation(s, withDistance) {
  return li(s.name || 'Substation (unnamed in OpenStreetMap)', [kvWords(s.voltages_kv), s.operator || 'operator not mapped', withDistance ? distanceWords(s.distance_m) : null, at(s.lat, s.lon)].filter(Boolean).join(' · '));
}
export function renderProject(p, withDistance) {
  return li(p.name || `REPD ${p.repd_ref}`, [`REPD ${p.repd_ref}`, p.technology || 'technology not stated', mwWords(p.capacity_mw), cap(p.status) || 'Status not stated',
    p.postcode || 'no postcode in the register', withDistance ? distanceWords(p.distance_m) : null, at(p.lat, p.lon)].filter(Boolean).join(' · '));
}
export function renderByName(r) {
  if (r.note && !r.substations.length && !r.projects.length) return `<p class="dim">${esc(r.note)}</p>`;
  return section('Substations', r.substations.map(s => renderSubstation(s)), 'No substation by that name in the data loaded.')
    + section('Projects (REPD)', r.projects.map(p => renderProject(p)), 'No REPD project by that name in the register loaded.')
    + section('Places', r.places.map(p => li(p.name, [cap(String(p.kind).replace(/_/g, ' ')), p.subtype, p.area, at(p.lat, p.lon)].filter(Boolean).join(' · '))), 'No place by that name in this generation.')
    + section('Lines and cables', r.lines.map(l => li(l.name, `${l.voltage_class} kV · ${l.runs} mapped run${l.runs === 1 ? '' : 's'} · ${distanceWords(l.length_m).replace(' (straight-line estimate)', '')} along the mapped points`)), 'No line by that name in the data loaded.');
}
export function renderByPostcode(r) {
  if (!r.postcode) return `<p class="dim">${esc(r.note || 'Not shaped like a UK postcode.')}</p>`;
  return section(`Projects (REPD) with postcode ${r.postcode.full ? r.postcode.full.replace(/(...)$/, ' $1') : r.postcode.outward}`, r.projects.map(p => renderProject(p)), 'No REPD project with that postcode in the register loaded.')
    + (r.places.length ? section('Postcode units', r.places.map(p => li(p.name, [p.area, at(p.lat, p.lon)].filter(Boolean).join(' · '))), '') : '')
    + (r.note ? `<p class="dim">${esc(r.note)}</p>` : '');
}
export function renderNearest(r) {
  return section(`Nearest substations carrying ${r.voltage_class === 'unknown' ? 'no stated voltage' : r.voltage_class + ' kV'}`, r.substations.map(s => renderSubstation(s, true)), r.note || 'None in this generation.')
    + `<p class="dim">${esc('Straight-line estimate, not a route; not a connection study.')}</p>`;
}
export function renderBox(r) {
  return section('Projects (REPD) in the 5 × 5 km square', r.projects.map(p => renderProject(p, true)), 'No REPD project in this square (register loaded).')
    + `<p class="dim">${esc('Distances from the centre are straight-line estimates. A capacity the register does not state reads "MW not stated", never 0.')}</p>`;
}
export function renderSources(manifests) {
  const ds = Object.values(manifests.datasets);
  return `<p>Generation ${esc(manifests.generation)}. ${ds.map(d => esc(d.attribution)).filter((x, i, a) => a.indexOf(x) === i).join(' ')}</p>`;
}
/** The hash #at=lat,lon (Drone View's form) -> [lat, lon] or null. */
export function hashPoint(hash) {
  const m = /(?:^|[#&])at=(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)/.exec(String(hash || ''));
  if (!m) return null;
  const lat = +m[1], lon = +m[2];
  return lat >= 49 && lat <= 61.5 && lon >= -9 && lon <= 2.5 ? [lat, lon] : null;
}

// ---- the page (only in a browser)
if (typeof document !== 'undefined' && document.getElementById('dv-search')) {
  const $ = id => document.getElementById(id), st = $('st'), out = $('out');
  const say = t => { st.textContent = t; };
  let plane = null, loading = null;
  const root = new URL('../data/search/', import.meta.url).href;
  async function open() {
    if (plane) return plane;
    if (!loading) loading = (async () => {
      say(`Loading the search engine (DuckDB-WASM ${DUCKDB_VERSION}) and the search plane…`);
      const manifests = await loadManifests(fetch, root);
      const duckdb = await import(`https://cdn.jsdelivr.net/npm/@duckdb/duckdb-wasm@${DUCKDB_VERSION}/+esm`);
      const { query } = await openDuckDBWasm(duckdb, duckdb.getJsDelivrBundles());
      $('src').innerHTML = renderSources(manifests);
      return (plane = createSearchPlane({ query, manifests }));
    })().catch(e => { loading = null; throw e; });
    return loading;
  }
  async function run(what, fn) {
    try {
      const s = await open(); say(what + '…');
      const t0 = performance.now(), html = await fn(s);
      out.innerHTML = html; say(`${what}: done in ${((performance.now() - t0) / 1000).toFixed(1)} s.`);
    } catch (e) {
      console.warn(e);
      say('Search could not load or run (the network is slow or offline, or a download was blocked). This is not the same as no result.');
    }
  }
  const p0 = hashPoint(location.hash);
  if (p0) { $('lat').value = p0[0]; $('lon').value = p0[1]; }
  $('kv').innerHTML = VOLTAGE_CLASSES.map(c => `<option value="${c}"${c === '132' ? ' selected' : ''}>${c === 'unknown' ? 'voltage not stated' : c === 'below_20' ? 'below 20 kV' : c + ' kV'}</option>`).join('');
  $('f-text').addEventListener('submit', e => {
    e.preventDefault();
    const q = $('q').value.trim();
    if (normalisePostcode(q)) run(`Postcode ${q}`, s => s.findByPostcode(q).then(renderByPostcode));
    else run(`Names holding “${q}”`, s => s.findByName(q).then(renderByName));
  });
  const point = () => { const lat = parseFloat($('lat').value), lon = parseFloat($('lon').value); return isFinite(lat) && isFinite(lon) ? [lat, lon] : null; };
  $('b-near').addEventListener('click', () => { const p = point(); if (!p) return say('Give a latitude and a longitude (or open with #at=lat,lon).'); run('Nearest substations', s => s.nearestByVoltage(p[0], p[1], $('kv').value, { n: 5 }).then(renderNearest)); });
  $('b-box').addEventListener('click', () => { const p = point(); if (!p) return say('Give a latitude and a longitude (or open with #at=lat,lon).'); run('Projects in the 5 × 5 km square', s => s.projectsInBox(p[0], p[1]).then(renderBox)); });
}
