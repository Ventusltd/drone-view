#!/usr/bin/env python3
"""Import one data-grid-gb site-imagery generation into imagery/sites/<generation>/ (imagery/README.md).

Input: the workflow artifact site-imagery-<run> of data-grid-gb's site-imagery workflow, as the zip GitHub serves
(`GET /repos/<repo>/actions/artifacts/<id>/zip`), or the same files as a folder. Only these members are taken:
index.json and run-report.json at the top, and per site folder <site-id>/: manifest.json, s2/s2-<date>.png,
s2/change-<date>-<date>.png, tiles/s2-<date>/<z>/<x>/<y>.png, s1/radar-<date>.png, s1/water-estimate-<date>.png,
flood/flood-zones.geojson and flood/flood-snapshot.json. Anything else (Esri Wayback bytes included), any absolute
path, any '..' and any link is refused, never written.

Before anything is written, every site must pass data-grid-gb's own verify rules (re-stated here, standard library only)
and a few more: the schema, "not live", the SHA-256 and bytes of every file, views with id, title, state, how, date,
source, licence and credit, live false, the line "Contains modified Copernicus Sentinel data <year>" on every Sentinel
view with the year(s) of its capture date(s), a capture date that matches the scene id and the title, "newer than the
basemap" only when the dates prove it, tiles only inside the site's 5 x 5 km box, PNG sizes as the box grid says, and
index.json naming each site's manifest with its SHA-256. Budgets: each site (8 MB), the generation (20 MB), the site
imagery line of docs/BUDGET.md (50 MB) and 50 MB a file. The generation folder must be new (generations are immutable).

The site folders are copied byte for byte, so each manifest keeps the SHA-256 data-grid-gb's index.json gives it;
import.json is written beside them with the source run, the artifact digest, what each kind of view is (measured,
derived or an estimate), the licences, and the SHA-256 and bytes of every file. Nothing here is live.
Usage: site_imagery_import.py import (--zip Z | --dir D) --run R [--source-repo Ventusltd/data-grid-gb] [--head-sha H]
                                     [--artifact-id A] [--artifact-digest sha256:H] [--root .]
       site_imagery_import.py verify DIR [DIR ...]
"""
from __future__ import annotations

import argparse, hashlib, json, math, re, stat, struct, sys, zipfile
from pathlib import Path

SCHEMA = "drone-view.site-imagery-import.v1"
SRC_SCHEMA = "data-grid-gb.site-imagery.v1"
SRC_INDEX_SCHEMA = "data-grid-gb.site-imagery-index.v1"
LABEL = "Dated satellite and flood views of a 5 x 5 km box; not live; not a survey"
FILE_MAX = 50 * 1000 * 1000
TOP_FILE = re.compile(r"^(index|run-report)\.json$")
SITE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
SITE_FILE = re.compile(
    r"^(manifest\.json|s2/s2-\d{8}\.png|s2/change-\d{8}-\d{8}\.png|tiles/s2-\d{8}/1[0-5]/\d{1,6}/\d{1,6}\.png"
    r"|s1/radar-\d{8}\.png|s1/water-estimate-\d{8}\.png|flood/flood-zones\.geojson|flood/flood-snapshot\.json)$")
VIEW_KEYS = ("id", "title", "state", "how", "kind", "date", "date_kind", "source", "licence", "credit", "live")
STATES = ("available", "not found", "failed", "not built")
SENTINEL_KINDS = ("optical", "change", "radar", "radar-water")
COPERNICUS = re.compile(r"^Contains modified Copernicus Sentinel data (\d{4})(?:-(\d{4}))?$")
PROVENANCE = {
    "optical": "measured: Copernicus Sentinel-2 L2A surface reflectance (B04, B03, B02), resampled to the box grid at 10 m",
    "change": "derived from two measured Sentinel-2 scenes (a simple NDVI difference); not a classification",
    "radar": "measured: Copernicus Sentinel-1 radiometrically terrain-corrected backscatter (VV), on the box grid",
    "radar-water": "an estimate derived from measured radar (VV below -18 dB): water, smooth surfaces and shadow all show dark",
    "flood-zones": "a published planning dataset (Environment Agency Flood Map for Planning), clipped to the box; not an event",
    "flood-snapshot": "EA warnings and river levels as of the run; a snapshot, not live",
    "basemap": "not stored here: Esri World Imagery, shown from Esri at view time",
    "wayback": "not stored here: Esri Wayback, shown from Esri at view time",
}
PNG_SIG = b"\x89PNG\r\n\x1a\n"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def human_date(d: str) -> str:
    """data-grid-gb's way of writing a date in a title: 3 Dec 2026."""
    y, m, day = (int(x) for x in d[:10].split("-"))
    return "%d %s %d" % (day, "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[m - 1], y)


def png_size(b: bytes):
    """(width, height, bit depth, colour type) from a PNG's IHDR, or None when it is not a PNG."""
    if len(b) < 33 or b[:8] != PNG_SIG or b[12:16] != b"IHDR":
        return None
    w, h, depth, ctype = struct.unpack(">IIBB", b[16:26])
    return w, h, depth, ctype


def tile_lonlat(z: int, x: int, y: int):
    """(west, south, east, north) of an XYZ web-mercator tile in degrees."""
    n = 2 ** z
    lat = lambda yy: math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * yy / n))))
    return x / n * 360 - 180, lat(y + 1), (x + 1) / n * 360 - 180, lat(y)


def read_zip(path: Path, limit: int) -> dict[str, bytes]:
    out = {}
    with zipfile.ZipFile(path) as z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if sum(i.file_size for i in infos) > limit:
            raise SystemExit(f"refused: the artifact unpacks to more than {limit:,} B")
        for i in infos:
            mode = i.external_attr >> 16
            if mode and stat.S_ISLNK(mode):
                raise SystemExit(f"refused: {i.filename!r} is a link")
            out[i.filename] = z.read(i)
    return out


def read_dir(path: Path, limit: int) -> dict[str, bytes]:
    out, total = {}, 0
    for p in sorted(path.rglob("*")):
        if p.is_symlink():
            raise SystemExit(f"refused: {p} is a link")
        if p.is_file():
            total += p.stat().st_size
            if total > limit:
                raise SystemExit(f"refused: the folder holds more than {limit:,} B")
            out[p.relative_to(path).as_posix()] = p.read_bytes()
    return out


def split_members(files: dict[str, bytes]):
    """Top files and {site: {relative path: bytes}}; refuses any member that is not a known product file."""
    top, sites = {}, {}
    for name, b in files.items():
        if name.startswith("/") or "\\" in name or ".." in name.split("/") or "" in name.split("/"):
            raise SystemExit(f"refused: unsafe member {name!r}")
        if len(b) > FILE_MAX:
            raise SystemExit(f"refused: {name} is {len(b):,} B, over 50 MB")
        if TOP_FILE.match(name):
            top[name] = b
            continue
        site, _, rel = name.partition("/")
        if not SITE_ID.match(site) or not SITE_FILE.match(rel):
            raise SystemExit(f"refused: unexpected member {name!r}")
        sites.setdefault(site, {})[rel] = b
    if "index.json" not in top:
        raise SystemExit("refused: no index.json")
    if not sites:
        raise SystemExit("refused: no site folder")
    return top, sites


def dates_of(v: dict) -> list[str]:
    return sorted(set(re.findall(r"\d{4}-\d{2}-\d{2}", "%s %s" % (v.get("date") or "", v.get("date_kind") or ""))))


def item_dates(src) -> list[str]:
    ids = [src.get(k) for k in ("item", "newer", "earlier")] if isinstance(src, dict) else []
    out = []
    for i in ids:
        m = re.search(r"_(\d{8})(?:T|_)", i or "")
        if m:
            d = m.group(1)
            out.append("%s-%s-%s" % (d[:4], d[4:6], d[6:]))
    return sorted(set(out))


def check_site(site: str, files: dict[str, bytes]) -> list[str]:
    """Problems in one site folder (empty = it passes). Fails closed: a missing piece is a problem, never a skip."""
    if "manifest.json" not in files:
        return [f"{site}: no manifest.json"]
    try:
        man = json.loads(files["manifest.json"])
    except ValueError as e:
        return [f"{site}: manifest.json does not parse: {e}"]
    p = []
    if man.get("schema") != SRC_SCHEMA:
        p.append(f"{site}: schema is {man.get('schema')!r}, expected {SRC_SCHEMA!r}")
    if man.get("not_live") is not True or "not live" not in (man.get("label") or ""):
        p.append(f"{site}: the manifest must say not_live: true and 'not live' in its label")
    if (man.get("site") or {}).get("id") != site:
        p.append(f"{site}: the manifest names site {(man.get('site') or {}).get('id')!r}")
    listed = man.get("files") or {}
    present = set(files) - {"manifest.json"}
    for rel in sorted(present - set(listed)):
        p.append(f"{site}: file not in the manifest: {rel}")
    for rel, meta in sorted(listed.items()):
        if rel not in files:
            p.append(f"{site}: listed file missing: {rel}")
        elif sha(files[rel]) != meta.get("sha256") or len(files[rel]) != meta.get("bytes"):
            p.append(f"{site}: SHA-256 or size differs from the manifest: {rel}")
    box = man.get("box") or {}
    bng, wgs = box.get("bounds_bng") or [], box.get("bounds_wgs84") or []
    if len(bng) != 4 or len(wgs) != 4:
        p.append(f"{site}: the manifest has no box bounds")
        return p
    gw, gh = round((bng[2] - bng[0]) / 10), round((bng[3] - bng[1]) / 10)
    if (bng[2] - bng[0], bng[3] - bng[1]) != (5000, 5000):
        p.append(f"{site}: the box is {bng[2] - bng[0]} x {bng[3] - bng[1]} m, not 5 x 5 km")
    for rel, b in sorted(files.items()):
        if rel.endswith(".png"):
            s = png_size(b)
            if not s:
                p.append(f"{site}: {rel} is not a PNG")
                continue
            want = (256, 256) if rel.startswith("tiles/") else (gw, gh)
            if s[:2] != want or s[2:] != (8, 6):
                p.append(f"{site}: {rel} is {s[0]}x{s[1]} depth {s[2]} type {s[3]}, expected {want[0]}x{want[1]} RGBA 8-bit")
            if rel.startswith("tiles/"):
                z, x, y = (int(k) for k in rel.rsplit(".", 1)[0].split("/")[-3:])
                w, s_, e, n = tile_lonlat(z, x, y)
                if not (w < wgs[2] and e > wgs[0] and s_ < wgs[3] and n > wgs[1]):
                    p.append(f"{site}: tile {rel} lies outside the 5 x 5 km box")
        elif rel.endswith(".geojson"):
            try:
                if json.loads(b).get("type") != "FeatureCollection":
                    p.append(f"{site}: {rel} is not a FeatureCollection")
            except ValueError:
                p.append(f"{site}: {rel} does not parse")
        elif rel == "flood/flood-snapshot.json":
            try:
                snap = json.loads(b)
                if not snap.get("retrieved_utc") or "not live" not in (snap.get("label") or ""):
                    p.append(f"{site}: the flood snapshot lacks its time or 'not live'")
            except ValueError:
                p.append(f"{site}: {rel} does not parse")
    gen = (man.get("generated_utc") or "")[:10]
    newest = (man.get("basemap") or {}).get("newest_capture")
    views = man.get("views") or []
    if not views:
        p.append(f"{site}: no views")
    seen = set()
    for v in views:
        vid = v.get("id")
        for k in VIEW_KEYS:
            if k not in v:
                p.append(f"{site}: view {vid} lacks {k}")
        if vid in seen:
            p.append(f"{site}: duplicate view id {vid}")
        seen.add(vid)
        if v.get("live") is not False:
            p.append(f"{site}: view {vid} is not marked live: false")
        if v.get("state") not in STATES:
            p.append(f"{site}: view {vid} has state {v.get('state')!r}")
        if v.get("newer_than_basemap") is True and not (newest and v.get("date") and v["date"][:10] > newest[:10]):
            p.append(f"{site}: view {vid} claims newer than the basemap without a later capture date")
        if "newer than the basemap" in (v.get("title") or "") and v.get("newer_than_basemap") is not True:
            p.append(f"{site}: view {vid} says newer than the basemap in its title only")
        if v.get("state") != "available":
            continue
        for rel in v.get("files") or []:
            if rel not in listed:
                p.append(f"{site}: view {vid} names a file not in the manifest: {rel}")
        if v.get("date") and gen and v["date"][:10] > gen:
            p.append(f"{site}: view {vid} is dated after the run")
        if v.get("kind") in SENTINEL_KINDS:
            ds = dates_of(v)
            m = COPERNICUS.match(v.get("credit") or "")
            if not ds:
                p.append(f"{site}: view {vid} has no capture date")
            elif not m:
                p.append(f"{site}: view {vid} lacks the line 'Contains modified Copernicus Sentinel data <year>'")
            else:
                yrs = sorted({d[:4] for d in ds})
                if (m.group(1), m.group(2) or m.group(1)) != (yrs[0], yrs[-1]):
                    p.append(f"{site}: view {vid} credit {v.get('credit')!r} does not match its capture year(s) {yrs}")
            ids = item_dates(v.get("source"))
            if ds and ids and ids != ds:
                p.append(f"{site}: view {vid} dates {ds} differ from its scene ids' dates {ids}")
            for d in ds:
                if human_date(d) not in (v.get("title") or ""):
                    p.append(f"{site}: view {vid} title does not say its capture date {human_date(d)}")
    return p


def check_index(top: dict, sites: dict) -> list[str]:
    try:
        idx = json.loads(top["index.json"])
    except ValueError as e:
        return [f"index.json does not parse: {e}"]
    p = []
    if idx.get("schema") != SRC_INDEX_SCHEMA or idx.get("not_live") is not True:
        p.append("index.json: schema or not_live missing")
    named = {s.get("id"): s for s in idx.get("sites") or []}
    if set(named) != set(sites):
        p.append(f"index.json names sites {sorted(named)}, the folders are {sorted(sites)}")
    for sid, files in sites.items():
        rec = named.get(sid) or {}
        if "manifest.json" in files and rec.get("manifest_sha256") != sha(files["manifest.json"]):
            p.append(f"index.json: {sid} manifest SHA-256 differs")
    return p


def tree_bytes(d: Path) -> int:
    return sum(p.stat().st_size for p in d.rglob("*") if p.is_file()) if d.is_dir() else 0


def import_generation(files: dict[str, bytes], run: str, root: Path, source_repo: str = "Ventusltd/data-grid-gb",
                      head_sha: str | None = None, artifact: dict | None = None, site_mb: float = 8,
                      generation_mb: float = 20, imagery_mb: float = 50) -> dict:
    if not re.fullmatch(r"\d{1,20}", str(run)):
        raise SystemExit(f"refused: run must be a number, got {run!r}")
    top, sites = split_members(files)
    probs = check_index(top, sites)
    for sid in sorted(sites):
        probs += check_site(sid, sites[sid])
    if probs:
        raise SystemExit("refused: the generation does not verify:\n  - " + "\n  - ".join(probs))
    idx = json.loads(top["index.json"])
    stamp = re.sub(r"\D", "", str(idx.get("generated_utc") or ""))[:12]
    if len(stamp) != 12:
        raise SystemExit("refused: index.json has no generated_utc to date the generation")
    gen = f"{stamp}-{run}"
    dest = root / "imagery" / "sites" / gen
    if dest.exists():
        raise SystemExit(f"refused: {dest} exists (generations are immutable)")
    out = dict(top)
    out.update({f"{sid}/{rel}": b for sid, fs in sites.items() for rel, b in fs.items()})
    total = sum(len(b) for b in out.values())
    for sid, fs in sites.items():
        sb = sum(len(b) for b in fs.values())
        if sb > site_mb * 1e6:
            raise SystemExit(f"refused: {sid} is {sb:,} B, over the {site_mb} MB a site may be (imagery/README.md)")
    if total > generation_mb * 1e6:
        raise SystemExit(f"refused: {total:,} B is over the generation allowance of {generation_mb} MB")
    line = tree_bytes(root / "imagery")
    if line + total > imagery_mb * 1e6:
        raise SystemExit(f"refused: the site imagery line would reach {(line + total) / 1e6:.1f} MB, over {imagery_mb} MB")
    site_recs = []
    for sid in sorted(sites):
        man = json.loads(sites[sid]["manifest.json"])
        site_recs.append({
            "id": sid, "repd_ref": man["site"].get("repd_ref"), "name": man["site"].get("name"),
            "manifest_sha256": sha(sites[sid]["manifest.json"]), "generated_utc": man.get("generated_utc"),
            "box_bounds_bng": man["box"]["bounds_bng"], "box_bounds_wgs84": man["box"]["bounds_wgs84"],
            "basemap_newest_capture": (man.get("basemap") or {}).get("newest_capture"),
            "files": len(sites[sid]), "bytes": sum(len(b) for b in sites[sid].values()),
            "views": [{k: v.get(k) for k in ("id", "kind", "state", "date", "title", "credit", "licence", "newer_than_basemap")}
                      | {"provenance": PROVENANCE.get(v.get("kind"), "as the manifest says")} for v in man["views"]],
        })
    manifest = {
        "schema": SCHEMA, "label": LABEL, "not_live": True, "generation": gen,
        "source": {"repo": source_repo, "workflow": "site-imagery", "run": str(run), "head_sha": head_sha,
                   "artifact": artifact or {}, "index_sha256": sha(top["index.json"])},
        "provenance": PROVENANCE,
        "licences": {
            "sentinel": "Contains modified Copernicus Sentinel data <year> (free, full and open); the year is on each view",
            "environment_agency": "Open Government Licence v3.0, as each EA service states (recorded per view)",
            "esri": "no Esri bytes are stored; Wayback and World Imagery views are shown from Esri under its terms",
        },
        "sites": site_recs,
        "files": {k: {"bytes": len(b), "sha256": sha(b)} for k, b in sorted(out.items())},
    }
    for k, b in out.items():
        q = dest / k
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_bytes(b)
    (dest / "import.json").write_text(json.dumps(manifest, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    return {"generation": gen, "path": dest.relative_to(root).as_posix(), "sites": sorted(sites), "files": len(out) + 1,
            "bytes": tree_bytes(dest), "imagery_line_bytes": tree_bytes(root / "imagery")}


def verify(gen_dir: Path) -> list[str]:
    """Every file in a generation folder against import.json, then every site against its own manifest."""
    try:
        m = json.loads((gen_dir / "import.json").read_text())
    except (OSError, ValueError) as e:
        return [f"import.json: {e}"]
    probs = []
    if m.get("schema") != SCHEMA or m.get("label") != LABEL or m.get("not_live") is not True:
        probs.append("import.json: schema, label or not_live changed")
    present = {p.relative_to(gen_dir).as_posix(): p for p in gen_dir.rglob("*") if p.is_file() and p.name != "import.json"}
    for k, rec in sorted((m.get("files") or {}).items()):
        if k not in present:
            probs.append(f"{k}: missing")
        elif sha(present[k].read_bytes()) != rec.get("sha256") or present[k].stat().st_size != rec.get("bytes"):
            probs.append(f"{k}: SHA-256 or size differs")
    for k in sorted(set(present) - set(m.get("files") or {})):
        probs.append(f"{k}: not in import.json")
    if probs:
        return probs
    try:
        top, sites = split_members({k: p.read_bytes() for k, p in present.items()})
    except SystemExit as e:
        return [str(e)]
    probs += check_index(top, sites)
    for sid in sorted(sites):
        probs += check_site(sid, sites[sid])
    return probs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("import")
    g = i.add_mutually_exclusive_group(required=True)
    g.add_argument("--zip", type=Path); g.add_argument("--dir", type=Path)
    i.add_argument("--run", required=True); i.add_argument("--source-repo", default="Ventusltd/data-grid-gb")
    i.add_argument("--head-sha"); i.add_argument("--artifact-id"); i.add_argument("--artifact-name")
    i.add_argument("--artifact-digest"); i.add_argument("--root", type=Path, default=Path("."))
    i.add_argument("--site-mb", type=float, default=8); i.add_argument("--generation-mb", type=float, default=20)
    i.add_argument("--imagery-mb", type=float, default=50)
    v = sub.add_parser("verify"); v.add_argument("dirs", type=Path, nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "import":
        if not re.fullmatch(r"Ventusltd/[A-Za-z0-9._-]+", a.source_repo):
            raise SystemExit("refused: the source must be a Ventusltd repository")
        limit = int(a.generation_mb * 1e6)
        files = read_zip(a.zip, limit) if a.zip else read_dir(a.dir, limit)
        art = {}
        if a.zip:
            zsha = sha(a.zip.read_bytes())
            if a.artifact_digest and a.artifact_digest.removeprefix("sha256:") != zsha:
                raise SystemExit(f"refused: the zip's SHA-256 {zsha} is not the artifact digest {a.artifact_digest}")
            art = {"id": a.artifact_id, "name": a.artifact_name, "digest": a.artifact_digest, "zip_sha256": zsha,
                   "digest_checked": bool(a.artifact_digest)}
        r = import_generation(files, a.run, a.root, a.source_repo, a.head_sha, art, a.site_mb, a.generation_mb, a.imagery_mb)
        print(json.dumps(r))
        return 0
    bad = 0
    for d in a.dirs:
        p = verify(d)
        bad += len(p)
        print(f"{d}: {'ok' if not p else '; '.join(p)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
