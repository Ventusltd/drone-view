#!/usr/bin/env python3
"""Build Drone View's search plane: partitioned Parquet for DuckDB-WASM, one immutable generation at a time.

    python3 search/build/build_search_plane.py --generation 202612070200 \
        --gridatlas <Ventusltd/gridatlas checkout> --out data/search \
        [--open-names <OS Open Names CSV zip or folder>]

Datasets (each with its own manifest: sources, licence, date, SHA-256 of every input and output file):
  substations/voltage_class=<c>/part-0.parquet   one row per substation and voltage class it carries (a 400/132 kV site is
                                                 in class 400 and in class 132, so "nearest 132 kV" reads one partition and
                                                 still finds it); a substation with no voltage tag is class "unknown"
  lines/voltage_class=<c>/part-0.parquet         one row per mapped run, with its mapped vertices, bounding box and length;
                                                 220 kV is its own class (GridAtlas publishes grid_220kv.geojson)
  repd/tile=<lat>_<lon>/part-0.parquet           one row per REPD reference, in 1-degree tiles, so a 5 x 5 km box reads at
                                                 most four small files; capacity 0 or blank is NULL (not stated), never 0
  places/kind=<kind>/part-0.parquet              named places: GridAtlas's airports, railway stations, data centres, power
                                                 plants and industrial sites (OpenStreetMap); towns and postcode units from
                                                 OS Open Names when --open-names is given (built in GitHub Actions, where
                                                 the OS download is reachable)

Rules kept (GridAtlas AGENTS.md, Explore Code build.py, data-grid-gb repd_columnar):
  - search and drawing are separate planes: nothing here is read to draw;
  - one pinned engine (DuckDB 1.1.3, the core inside DuckDB-WASM 1.29.0), one thread, rows in a total order: the same inputs
    give the same bytes; no wall-clock time is written anywhere;
  - ZSTD Parquet, rows sorted for row-group pruning; every file read back and its row count checked after writing;
  - unknown is never zero (voltage, capacity); a REPD operator is kept only where the register published it as such
    (applicant_publication_state REPD_AS_PUBLISHED); proximity never establishes identity;
  - the output generation folder must not exist: a generation is never edited, only replaced by a new one.
Lane DATA-1 (Drone View swarm, 7 December 2026). Apache-2.0 for this code; the data keep their own licences (see the manifests).
"""
import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
import zipfile
from pathlib import Path

import duckdb

ENGINE = '1.1.3'
ATLAS_RELEASE = 'atlas/releases/202608300453-atlas-v9/data'
REPD_PARQUET = 'data/repd_projects_202611132345.parquet'
REPD_MANIFEST = 'data/repd_v9_manifest_202611132345.json'
LINE_FILES = {'400': 'grid_400kv.geojson', '275': 'grid_275kv.geojson', '220': 'grid_220kv.geojson', '132': 'grid_132kv.geojson', '66': 'grid_66kv.geojson'}
PLACE_FILES = {'airport': 'airports.geojson', 'rail_station': 'railways.geojson', 'datacentre': 'datacentres.geojson',
               'power_plant': 'power_plants.geojson', 'industrial_site': 'industrial_offtakers.geojson'}
ROW_GROUP = 4096
OSM = {'upstream': 'OpenStreetMap contributors', 'licence': 'ODbL-1.0', 'licence_url': 'https://opendatacommons.org/licenses/odbl/1-0/',
       'attribution': '© OpenStreetMap contributors (ODbL 1.0), via GridAtlas atlas-v9'}
OGL = {'licence': 'OGL-UK-3.0', 'licence_url': 'https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/'}


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def norm_name(s):
    """The search key for a name: the same rule as normaliseName() in src/search/search-plane.mjs (tests compare them)."""
    if s is None:
        return None
    t = unicodedata.normalize('NFKD', str(s))
    t = ''.join(c for c in t if not unicodedata.combining(c)).lower().replace('&', ' and ')
    t = re.sub(r'[^a-z0-9]+', ' ', t).strip()
    return t or None


def norm_postcode(s):
    """'me13 9ee' -> 'ME139EE'; None when it is not shaped like a UK postcode (the same rule as normalisePostcode())."""
    if s is None:
        return None
    t = re.sub(r'[^A-Za-z0-9]', '', str(s)).upper()
    return t if re.fullmatch(r'[A-Z]{1,2}[0-9][A-Z0-9]?[0-9][A-Z]{2}', t) else None


def kv_list(tag):
    out = []
    for t in re.split(r'[;,:]', '' if tag is None else str(tag)):
        try:
            v = float(t)
        except ValueError:
            continue
        if v > 0:
            out.append(round(v / 1000.0, 3))
    return sorted(set(out), reverse=True)


def voltage_class(kv):
    """GridAtlas's classes, with 220 kV kept apart (it is not 275 kV) and below 20 kV said as such."""
    return '400' if kv >= 350 else '275' if kv >= 250 else '220' if kv >= 200 else '132' if kv >= 100 else '66' if kv >= 50 else '33' if kv >= 20 else 'below_20'


def tile_of(lat, lon):
    return f'{math.floor(lat)}_{math.floor(lon)}'


def length_m(lats, lons):
    tot = 0.0
    for i in range(1, len(lats)):
        a = math.sin(math.radians(lats[i] - lats[i - 1]) / 2) ** 2 + math.cos(math.radians(lats[i - 1])) * math.cos(math.radians(lats[i])) * math.sin(math.radians(lons[i] - lons[i - 1]) / 2) ** 2
        tot += 2 * 6378137 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return round(tot, 1)


def git_commit(repo):
    try:
        return subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return None


class Writer:
    """Writes one dataset's partitions through DuckDB (pinned, one thread) and records each file."""

    def __init__(self, con, root, name):
        self.con, self.root, self.name, self.files = con, root / name, name, []
        self.root.mkdir(parents=True)

    def write(self, key, value, columns, rows, order):
        part = self.root / f'{key}={value}'
        part.mkdir()
        path = part / 'part-0.parquet'
        cols = ', '.join(f'"{c}" {t}' for c, t in columns)
        self.con.execute('DROP TABLE IF EXISTS t')
        self.con.execute(f'CREATE TABLE t ({cols})')
        self.con.executemany(f'INSERT INTO t VALUES ({", ".join("?" for _ in columns)})', rows)
        self.con.execute(f"COPY (SELECT * FROM t ORDER BY {order}) TO '{path}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE {ROW_GROUP})")
        back = self.con.execute(f"SELECT count(*) FROM read_parquet('{path}', hive_partitioning = false)").fetchone()[0]
        if back != len(rows):
            raise SystemExit(f'{path}: wrote {len(rows)} rows, read back {back}')
        self.files.append({'path': f'{key}={value}/part-0.parquet', 'partition': {key: value}, 'rows': len(rows), 'bytes': path.stat().st_size, 'sha256': sha256(path)})
        return path

    def schema(self, columns):
        return [{'name': c, 'type': t} for c, t in columns]


def source_entry(path, root, extra):
    p = Path(path)
    rel = str(p.relative_to(root)) if root and str(p).startswith(str(root)) else p.name
    return {**extra, 'path': rel, 'bytes': p.stat().st_size, 'sha256': sha256(p)}


def build_substations(con, out, ga, ga_commit, gen):
    src = ga / ATLAS_RELEASE / 'grid_substations.geojson'
    feats = json.loads(src.read_text(encoding='utf-8'))['features']
    columns = [('sub_id', 'INTEGER'), ('name', 'VARCHAR'), ('name_norm', 'VARCHAR'), ('operator', 'VARCHAR'), ('voltage_tag', 'VARCHAR'),
               ('voltages_kv', 'DOUBLE[]'), ('top_kv', 'DOUBLE'), ('voltage_class', 'VARCHAR'), ('lat', 'DOUBLE'), ('lon', 'DOUBLE')]
    by = {}
    for i, f in enumerate(feats):
        g = f.get('geometry') or {}
        if g.get('type') != 'Point':
            continue
        p = f.get('properties') or {}
        kvs = kv_list(p.get('voltage'))
        classes = sorted({voltage_class(v) for v in kvs}) or ['unknown']
        row = [i, p.get('name') or None, norm_name(p.get('name')), p.get('operator') or None, p.get('voltage') or None,
               kvs, kvs[0] if kvs else None, None, g['coordinates'][1], g['coordinates'][0]]
        for c in classes:
            r = list(row); r[7] = c
            by.setdefault(c, []).append(r)
    w = Writer(con, out, 'substations')
    for c in sorted(by):
        w.write('voltage_class', c, columns, by[c], 'lat, lon, sub_id')
    return w, columns, {
        'description': 'Substations mapped in OpenStreetMap, as GridAtlas atlas-v9 publishes them; one row per substation and voltage class it carries.',
        'partition_key': 'voltage_class', 'licence': OSM['licence'], 'licence_url': OSM['licence_url'], 'attribution': OSM['attribution'],
        'sources': [source_entry(src, ga, {'name': 'GridAtlas atlas-v9 grid_substations.geojson', 'repository': 'Ventusltd/gridatlas', 'commit': ga_commit,
                                            'release': '202608300453-atlas-v9', 'date': '2026-08-30', **OSM})],
        'notes': ['A substation with no voltage tag is class "unknown": never 0 kV and never another class.',
                  'A substation is in every class it carries (Bicker Fen 400/132 kV is in class 400 and in class 132), so a voltage is never hidden behind the top one.',
                  '220 kV is its own class, not 275 kV.', 'Locations are OpenStreetMap points, not surveyed.'],
        'counts': {'substations': len({r[0] for v in by.values() for r in v}), 'rows': sum(len(v) for v in by.values())}}


def build_lines(con, out, ga, ga_commit, gen):
    columns = [('line_id', 'INTEGER'), ('part', 'INTEGER'), ('name', 'VARCHAR'), ('name_norm', 'VARCHAR'), ('operator', 'VARCHAR'), ('voltage_tag', 'VARCHAR'),
               ('voltage_class', 'VARCHAR'), ('n_points', 'INTEGER'), ('length_m', 'DOUBLE'), ('min_lat', 'DOUBLE'), ('max_lat', 'DOUBLE'),
               ('min_lon', 'DOUBLE'), ('max_lon', 'DOUBLE'), ('lats', 'DOUBLE[]'), ('lons', 'DOUBLE[]')]
    w = Writer(con, out, 'lines')
    sources, counts = [], {}
    for c, fn in LINE_FILES.items():
        src = ga / ATLAS_RELEASE / fn
        feats = json.loads(src.read_text(encoding='utf-8'))['features']
        rows = []
        for i, f in enumerate(feats):
            g = f.get('geometry') or {}
            parts = [g['coordinates']] if g.get('type') == 'LineString' else g.get('coordinates') or [] if g.get('type') == 'MultiLineString' else []
            p = f.get('properties') or {}
            for k, part in enumerate(parts):
                if not part or len(part) < 2:
                    continue
                lats, lons = [pt[1] for pt in part], [pt[0] for pt in part]
                rows.append([i, k, p.get('name') or None, norm_name(p.get('name')), p.get('operator') or None, p.get('voltage') or None, c, len(part),
                             length_m(lats, lons), min(lats), max(lats), min(lons), max(lons), lats, lons])
        w.write('voltage_class', c, columns, rows, 'min_lat, min_lon, line_id, part')
        counts[c] = len(rows)
        sources.append(source_entry(src, ga, {'name': f'GridAtlas atlas-v9 {fn}', 'repository': 'Ventusltd/gridatlas', 'commit': ga_commit,
                                              'release': '202608300453-atlas-v9', 'date': '2026-08-30', **OSM}))
    return w, columns, {
        'description': 'Power lines and cables mapped in OpenStreetMap, by voltage class, as GridAtlas atlas-v9 publishes them; one row per mapped run with its own mapped vertices.',
        'partition_key': 'voltage_class', 'licence': OSM['licence'], 'licence_url': OSM['licence_url'], 'attribution': OSM['attribution'], 'sources': sources,
        'notes': ['Vertices are the source way\'s own mapped points, in order; nothing is simplified here.',
                  'Overhead or underground is not recorded in these files and is not claimed here.', 'Length is a straight-line sum between mapped points (R 6,378,137 m).'],
        'counts': counts}


def build_repd(con, out, ga, ga_commit, gen):
    src, man = ga / REPD_PARQUET, ga / REPD_MANIFEST
    m = json.loads(man.read_text(encoding='utf-8'))
    if sha256(src) != m['parquet']['sha256']:
        raise SystemExit(f'{src}: SHA-256 is not the one its manifest pins ({m["parquet"]["sha256"]})')
    rows_in = con.execute(f"SELECT repd_ref, name, repd_address_display, repd_postcode, postcode_valid, county, region, country, planning_authority, technology, "
                          f"repd_technology, status, capacity_mw, repd_operator_or_applicant, applicant_publication_state, latitude, longitude, source_row, "
                          f"source_record_updated FROM read_parquet('{src}') ORDER BY source_row").fetchall()
    columns = [('repd_ref', 'VARCHAR'), ('name', 'VARCHAR'), ('name_norm', 'VARCHAR'), ('address', 'VARCHAR'), ('postcode', 'VARCHAR'), ('postcode_norm', 'VARCHAR'),
               ('postcode_valid', 'BOOLEAN'), ('county', 'VARCHAR'), ('region', 'VARCHAR'), ('country', 'VARCHAR'), ('planning_authority', 'VARCHAR'),
               ('technology', 'VARCHAR'), ('repd_technology', 'VARCHAR'), ('status', 'VARCHAR'), ('capacity_mw', 'DOUBLE'), ('capacity_stated', 'BOOLEAN'),
               ('operator', 'VARCHAR'), ('lat', 'DOUBLE'), ('lon', 'DOUBLE'), ('tile', 'VARCHAR'), ('source_row', 'INTEGER'), ('source_record_updated', 'VARCHAR')]
    by, not_stated, withheld, no_point = {}, 0, 0, 0
    for r in rows_in:
        (ref, name, addr, pc, pcv, county, region, country, lpa, tech, rtech, status, mw, op, pub, lat, lon, srow, upd) = r
        if lat is None or lon is None:
            no_point += 1
            continue
        stated = mw is not None and mw > 0
        not_stated += 0 if stated else 1
        shown = op if (pub == 'REPD_AS_PUBLISHED' and op) else None
        withheld += 1 if (op and shown is None) else 0
        t = tile_of(lat, lon)
        by.setdefault(t, []).append([ref, name, norm_name(name), addr, pc, norm_postcode(pc), pcv, county, region, country, lpa, tech, rtech, status,
                                     mw if stated else None, stated, shown, lat, lon, t, srow, upd])
    w = Writer(con, out, 'repd')
    for t in sorted(by):
        w.write('tile', t, columns, by[t], 'lat, lon, repd_ref')
    # the lookup: one small file a search reads first (name and postcode keys with their tile), so a name or a postcode
    # touches one file and then only the tiles that hold the answers, not all of them
    lk = out / 'repd' / 'lookup.parquet'
    con.execute('DROP TABLE IF EXISTS lk')
    con.execute('CREATE TABLE lk (repd_ref VARCHAR, name_norm VARCHAR, postcode_norm VARCHAR, tile VARCHAR)')
    con.executemany('INSERT INTO lk VALUES (?, ?, ?, ?)', [[r[0], r[2], r[5], r[19]] for v in by.values() for r in v])
    con.execute(f"COPY (SELECT * FROM lk ORDER BY name_norm, repd_ref) TO '{lk}' (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE {ROW_GROUP})")
    nlk = con.execute(f"SELECT count(*) FROM read_parquet('{lk}', hive_partitioning = false)").fetchone()[0]
    if nlk != sum(len(v) for v in by.values()):
        raise SystemExit(f'{lk}: row count {nlk} read back')
    w.files.append({'path': 'lookup.parquet', 'partition': None, 'role': 'lookup', 'rows': nlk, 'bytes': lk.stat().st_size, 'sha256': sha256(lk)})
    s = m['source']
    return w, columns, {
        'description': 'Renewable Energy Planning Database projects (DESNZ), one row per REPD reference, in 1-degree tiles.',
        'partition_key': 'tile', 'licence': OGL['licence'], 'licence_url': OGL['licence_url'],
        'attribution': 'Contains public sector information licensed under the Open Government Licence v3.0 (DESNZ, Renewable Energy Planning Database); typed by GridAtlas V9.',
        'sources': [source_entry(src, ga, {'name': 'GridAtlas REPD Parquet (DESNZ REPD, typed by DuckDB 1.3.2)', 'repository': 'Ventusltd/gridatlas', 'commit': ga_commit,
                                            'generation': m.get('generation'), 'date': '2026-11-13', **OGL,
                                            'upstream': {'publisher': 'Department for Energy Security and Net Zero', 'file': s.get('file'), 'url': s.get('url'),
                                                         'sha256': s.get('sha256'), 'official_sha256': s.get('official_sha256'), 'published': s.get('published')}}),
                    source_entry(man, ga, {'name': 'GridAtlas REPD manifest (pins the Parquet SHA-256)', 'repository': 'Ventusltd/gridatlas', 'commit': ga_commit, **OGL})],
        'notes': ['capacity_mw is NULL where the register states no capacity (0 or blank in the source): capacity_stated is false. Unknown is never 0 MW.',
                  'operator is NULL unless the register published it as REPD_AS_PUBLISHED (an applicant may be a private person).',
                  'Two projects at one point with one name (Cleve Hill solar 6502 and battery 7856) are two rows: nothing is merged by name.',
                  'Locations are the register\'s own coordinates; proximity never establishes a project\'s identity.'],
        'counts': {'rows': sum(len(v) for v in by.values()), 'capacity_not_stated': not_stated, 'operator_withheld': withheld, 'without_point': no_point},
        'lookup': {'path': 'lookup.parquet', 'columns': ['repd_ref', 'name_norm', 'postcode_norm', 'tile'], 'use': 'read first for a name or a postcode, then only the tiles it names'}}


def open_names_rows(path):
    """OS Open Names CSV (no header; column order from the product's Doc/OS_Open_Names_Header.csv): populated places and postcodes."""
    import csv
    import io
    hdr = ['ID', 'NAMES_URI', 'NAME1', 'NAME1_LANG', 'NAME2', 'NAME2_LANG', 'TYPE', 'LOCAL_TYPE', 'GEOMETRY_X', 'GEOMETRY_Y', 'MOST_DETAIL_VIEW_RES',
           'LEAST_DETAIL_VIEW_RES', 'MBR_XMIN', 'MBR_YMIN', 'MBR_XMAX', 'MBR_YMAX', 'POSTCODE_DISTRICT', 'POSTCODE_DISTRICT_URI', 'POPULATED_PLACE',
           'POPULATED_PLACE_URI', 'POPULATED_PLACE_TYPE', 'DISTRICT_BOROUGH', 'DISTRICT_BOROUGH_URI', 'DISTRICT_BOROUGH_TYPE', 'COUNTY_UNITARY',
           'COUNTY_UNITARY_URI', 'COUNTY_UNITARY_TYPE', 'REGION', 'REGION_URI', 'COUNTRY', 'COUNTRY_URI', 'RELATED_SPATIAL_OBJECT', 'SAME_AS_DBPEDIA', 'SAME_AS_GEONAMES']
    p = Path(path)
    members = []
    if p.is_dir():
        members = [(q.name, q.open('rb')) for q in sorted(p.rglob('*.csv')) if 'Header' not in q.name]
    else:
        z = zipfile.ZipFile(p)
        members = [(n, z.open(n)) for n in sorted(z.namelist()) if n.lower().endswith('.csv') and '/data/' in n.lower()]
    for name, fh in members:
        for rec in csv.reader(io.TextIOWrapper(fh, encoding='utf-8')):
            if len(rec) < len(hdr):
                continue
            d = dict(zip(hdr, rec))
            if d['TYPE'] == 'populatedPlace' or d['LOCAL_TYPE'] == 'Postcode':
                yield d


def bng_to_wgs84_helmert(e, n):
    """OSGB36 National Grid (E, N) to WGS84 lat, lon by the standard Helmert transform: within about 5 m (no OSTN15 grid here).
    The manifest says so; a place is a search result, never a surveyed position."""
    a, b, F0, lat0, lon0, N0, E0 = 6377563.396, 6356256.909, 0.9996012717, math.radians(49), math.radians(-2), -100000, 400000
    e2 = 1 - (b * b) / (a * a); nn = (a - b) / (a + b)
    lat, M = lat0, 0
    while True:
        lat = (n - N0 - M) / (a * F0) + lat
        Ma = (1 + nn + 1.25 * nn ** 2 + 1.25 * nn ** 3) * (lat - lat0)
        Mb = (3 * nn + 3 * nn ** 2 + 2.625 * nn ** 3) * math.sin(lat - lat0) * math.cos(lat + lat0)
        Mc = (1.875 * nn ** 2 + 1.875 * nn ** 3) * math.sin(2 * (lat - lat0)) * math.cos(2 * (lat + lat0))
        Md = 35 / 24 * nn ** 3 * math.sin(3 * (lat - lat0)) * math.cos(3 * (lat + lat0))
        M = b * F0 * (Ma - Mb + Mc - Md)
        if abs(n - N0 - M) < 0.00001:
            break
    s, c, t = math.sin(lat), math.cos(lat), math.tan(lat)
    nu = a * F0 / math.sqrt(1 - e2 * s * s); rho = a * F0 * (1 - e2) / (1 - e2 * s * s) ** 1.5; eta2 = nu / rho - 1
    VII, VIII = t / (2 * rho * nu), t / (24 * rho * nu ** 3) * (5 + 3 * t * t + eta2 - 9 * t * t * eta2)
    IX, X = t / (720 * rho * nu ** 5) * (61 + 90 * t * t + 45 * t ** 4), 1 / (c * nu)
    XI, XII = 1 / (c * 6 * nu ** 3) * (nu / rho + 2 * t * t), 1 / (c * 120 * nu ** 5) * (5 + 28 * t * t + 24 * t ** 4)
    XIIA = 1 / (c * 5040 * nu ** 7) * (61 + 662 * t * t + 1320 * t ** 4 + 720 * t ** 6)
    dE = e - E0
    phi = lat - VII * dE ** 2 + VIII * dE ** 4 - IX * dE ** 6
    lam = lon0 + X * dE - XI * dE ** 3 + XII * dE ** 5 - XIIA * dE ** 7
    # OSGB36 -> WGS84 (Helmert)
    H = 0
    x1 = (nu / F0 + H) * math.cos(phi) * math.cos(lam); y1 = (nu / F0 + H) * math.cos(phi) * math.sin(lam); z1 = ((1 - e2) * nu / F0 + H) * math.sin(phi)
    tx, ty, tz, sc = 446.448, -125.157, 542.060, -20.4894e-6
    rx, ry, rz = [math.radians(v / 3600) for v in (0.1502, 0.2470, 0.8421)]
    x2 = tx + (1 + sc) * x1 - rz * y1 + ry * z1; y2 = ty + rz * x1 + (1 + sc) * y1 - rx * z1; z2 = tz - ry * x1 + rx * y1 + (1 + sc) * z1
    a2, b2 = 6378137.0, 6356752.3141; e22 = 1 - b2 * b2 / (a2 * a2); p = math.hypot(x2, y2)
    phi2 = math.atan2(z2, p * (1 - e22))
    for _ in range(10):
        nu2 = a2 / math.sqrt(1 - e22 * math.sin(phi2) ** 2); phi2 = math.atan2(z2 + e22 * nu2 * math.sin(phi2), p)
    return round(math.degrees(phi2), 6), round(math.degrees(math.atan2(y2, x2)), 6)


def build_places(con, out, ga, ga_commit, gen, open_names):
    columns = [('place_id', 'VARCHAR'), ('name', 'VARCHAR'), ('name_norm', 'VARCHAR'), ('kind', 'VARCHAR'), ('subtype', 'VARCHAR'), ('operator', 'VARCHAR'),
               ('postcode', 'VARCHAR'), ('postcode_norm', 'VARCHAR'), ('area', 'VARCHAR'), ('lat', 'DOUBLE'), ('lon', 'DOUBLE')]
    w = Writer(con, out, 'places')
    sources, counts = [], {}
    for kind, fn in PLACE_FILES.items():
        src = ga / ATLAS_RELEASE / fn
        feats = json.loads(src.read_text(encoding='utf-8'))['features']
        rows = []
        for i, f in enumerate(feats):
            g = f.get('geometry') or {}
            p = f.get('properties') or {}
            if g.get('type') != 'Point' or not p.get('name'):
                continue
            rows.append([f'{kind}:{i}', p['name'], norm_name(p['name']), kind, p.get('type') or None, p.get('operator') or None, None, None, None,
                         g['coordinates'][1], g['coordinates'][0]])
        w.write('kind', kind, columns, rows, 'name_norm, place_id')
        counts[kind] = len(rows)
        sources.append(source_entry(src, ga, {'name': f'GridAtlas atlas-v9 {fn}', 'repository': 'Ventusltd/gridatlas', 'commit': ga_commit,
                                              'release': '202608300453-atlas-v9', 'date': '2026-08-30', **OSM}))
    licence, attribution = OSM['licence'], OSM['attribution']
    notes = ['Named points only; an unnamed point is left out, not given a made-up name.']
    if open_names:
        pp, pc = [], []
        for d in open_names_rows(open_names):
            try:
                lat, lon = bng_to_wgs84_helmert(float(d['GEOMETRY_X']), float(d['GEOMETRY_Y']))
            except ValueError:
                continue
            area = ', '.join(x for x in (d['DISTRICT_BOROUGH'] or d['COUNTY_UNITARY'], d['REGION'] or d['COUNTRY']) if x) or None
            if d['LOCAL_TYPE'] == 'Postcode':
                pc.append([f"postcode:{d['ID']}", d['NAME1'], norm_name(d['NAME1']), 'postcode', 'Postcode', None, d['NAME1'], norm_postcode(d['NAME1']), area, lat, lon])
            else:
                pp.append([f"place:{d['ID']}", d['NAME1'], norm_name(d['NAME1']), 'populated_place', d['LOCAL_TYPE'] or None, None, None, None, area, lat, lon])
                if d['NAME2']:
                    pp.append([f"place:{d['ID']}:2", d['NAME2'], norm_name(d['NAME2']), 'populated_place', d['LOCAL_TYPE'] or None, None, None, None, area, lat, lon])
        w.write('kind', 'populated_place', columns, pp, 'name_norm, place_id')
        w.write('kind', 'postcode', columns, pc, 'postcode_norm, place_id')
        counts['populated_place'], counts['postcode'] = len(pp), len(pc)
        op = Path(open_names)
        sources.append({'name': 'OS Open Names (CSV)', 'publisher': 'Ordnance Survey', **OGL, 'path': op.name,
                        'bytes': op.stat().st_size if op.is_file() else None, 'sha256': sha256(op) if op.is_file() else None,
                        'attribution': 'Contains OS data © Crown copyright and database right 2026; contains Royal Mail data © Royal Mail copyright and database right 2026; '
                                       'contains National Statistics data © Crown copyright and database right 2026'})
        licence = 'ODbL-1.0 (kinds from GridAtlas) and OGL-UK-3.0 (kinds populated_place and postcode)'
        attribution += '; ' + sources[-1]['attribution']
        notes.append('OS Open Names positions are converted from British National Grid with the Helmert transform (within about 5 m); a place is a search result, not a surveyed position.')
    else:
        notes.append('Towns and postcode units (OS Open Names) are not in this generation: the OS download is not reachable from the build machine. '
                     'The search-plane workflow builds them in GitHub Actions; until then a postcode is found through the REPD register\'s own postcodes only.')
    return w, columns, {'description': 'Named places to find by name or postcode.', 'partition_key': 'kind', 'licence': licence,
                        'attribution': attribution, 'sources': sources, 'notes': notes, 'counts': counts}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--generation', required=True, help='yyyymmddhhmm; the folder data/search/<generation> must not exist')
    ap.add_argument('--gridatlas', required=True, help='a checkout of Ventusltd/gridatlas')
    ap.add_argument('--out', required=True, help='the search plane root (data/search)')
    ap.add_argument('--open-names', help='OS Open Names CSV zip or folder (optional)')
    a = ap.parse_args()
    if not re.fullmatch(r'\d{12}', a.generation):
        raise SystemExit('generation must be yyyymmddhhmm')
    if duckdb.__version__ != ENGINE:
        raise SystemExit(f'DuckDB {duckdb.__version__}: the search plane is built with DuckDB {ENGINE} (the core inside DuckDB-WASM 1.29.0); pip install duckdb=={ENGINE}')
    ga, root = Path(a.gridatlas).resolve(), Path(a.out).resolve()
    out = root / a.generation
    if out.exists():
        raise SystemExit(f'{out} exists: a generation is never edited; build a new one')
    ga_commit = git_commit(ga)
    con = duckdb.connect()
    con.execute('SET threads = 1')
    out.mkdir(parents=True)
    me = Path(__file__).resolve()
    index = {'schema': 'drone-view.search-plane.v1', 'generation': a.generation, 'engine': {'duckdb': ENGINE, 'reader': 'DuckDB-WASM 1.29.0 (DuckDB core 1.1.1)'},
             'builder': {'path': 'search/build/build_search_plane.py', 'sha256': sha256(me)},
             'parquet': {'compression': 'ZSTD', 'row_group_size': ROW_GROUP, 'hive_style_paths': True, 'read_with': 'hive_partitioning = false (the key is also a column)'},
             'rules': ['Search plane only: nothing here is read to draw (GridAtlas AGENTS.md: search and drawing are separate data planes).',
                       'Unknown is never zero. Illustrative public data, not live.'],
             'datasets': []}
    for name, fn in (('substations', build_substations), ('lines', build_lines), ('repd', build_repd), ('places', build_places)):
        w, columns, meta = fn(con, out, ga, ga_commit, a.generation) if name != 'places' else fn(con, out, ga, ga_commit, a.generation, a.open_names)
        man = {'schema': 'drone-view.search-dataset.v1', 'dataset': name, 'generation': a.generation, **meta, 'columns': w.schema(columns),
               'files': w.files, 'rows': sum(f['rows'] for f in w.files if f.get('role') != 'lookup'), 'bytes': sum(f['bytes'] for f in w.files),
               'builder': index['builder'], 'engine': index['engine'], 'parquet': index['parquet']}
        mp = out / name / 'manifest.json'
        mp.write_text(json.dumps(man, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
        index['datasets'].append({'name': name, 'manifest': f'{name}/manifest.json', 'manifest_sha256': sha256(mp), 'rows': man['rows'], 'bytes': man['bytes'],
                                  'files': len(w.files), 'licence': man['licence']})
        print(f'{name}: {man["rows"]:,} rows in {len(w.files)} files, {man["bytes"]:,} bytes')
    index['bytes'] = sum(d['bytes'] for d in index['datasets'])
    (out / 'manifest.json').write_text(json.dumps(index, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print(f'generation {a.generation}: {index["bytes"]:,} bytes of Parquet; manifest {out / "manifest.json"}')


if __name__ == '__main__':
    main()
