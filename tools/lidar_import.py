#!/usr/bin/env python3
"""Import one square of derived LiDAR terrain tiles into lidar/terrain/<SQUARE>/<generation>/ (lidar/README.md, step 2).

Input: the tiles tarball that cosmic's lidar-tr06 workflow publishes as a Release asset (members lidar/index.json,
lidar/sources.json and lidar/<sq>/<z>/<x>/<y>.png). Only those member kinds are taken; anything else, any absolute
path and any '..' is refused, never written. The generation folder is new or the import stops (generations are
immutable). A manifest (lidar/manifest.schema.json) records the source, the licence, the survey years as the source
gives them (none: "years vary", never invented) and the SHA-256 and bytes of every file. Budgets are checked before
anything is written: the square's allowance, the whole LiDAR line of docs/BUDGET.md, and 50 MB per file.
Standard library only.
Usage: lidar_import.py --tarball T --square TR06 --source-repo Ventusltd/cosmic --release lidar-tr06 --run 47726047913
                       [--root .] [--square-mb 20] [--lidar-mb 300]
"""
from __future__ import annotations

import argparse, hashlib, io, json, re, sys, tarfile
from pathlib import Path

LABEL = "estimated from LiDAR, not a survey"
SCHEMA = "drone-view.lidar-generation-manifest.v1"
# What cosmic's lidar-tr06 workflow publishes in its tarball (seen in run 47726047913): index.json, probe.json (the
# encodings it measured), sources-<sq>.json (what it downloaded, with SHA-256) and the tiles.
MEMBER = re.compile(r"^lidar/(index\.json|probe\.json|sources(-[a-z0-9]{4})?\.json|[a-z0-9]{4}/\d{1,2}/\d{1,7}/\d{1,7}\.(png|webp))$")
FILE_MAX = 50 * 1024 * 1024


def read_members(tarball: Path) -> dict[str, bytes]:
    out = {}
    with tarfile.open(tarball, "r:gz") as t:
        for m in t.getmembers():
            name = m.name[2:] if m.name.startswith("./") else m.name
            if m.isdir() and (name.rstrip("/") in ("lidar", "", ".") or name.startswith("lidar/")):
                continue
            if not m.isfile():
                raise SystemExit(f"refused: {m.name!r} is not a regular file")
            if name.startswith("/") or ".." in Path(name).parts or not MEMBER.match(name):
                raise SystemExit(f"refused: unexpected member {m.name!r}")
            if m.size > FILE_MAX:
                raise SystemExit(f"refused: {name} is {m.size:,} B, over 50 MB")
            out[name[len("lidar/"):]] = t.extractfile(m).read()
    if "index.json" not in out:
        raise SystemExit("refused: the tarball has no lidar/index.json")
    return out


def lidar_bytes(root: Path) -> int:
    d = root / "lidar"
    return sum(p.stat().st_size for p in d.rglob("*") if p.is_file()) if d.is_dir() else 0


def import_square(tarball: Path, square: str, source_repo: str, release: str, run: str, root: Path,
                  square_mb: float = 20, lidar_mb: float = 300) -> dict:
    sq = square.upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}", sq):
        raise SystemExit(f"refused: square must look like TR06, got {square!r}")
    files = read_members(tarball)
    idx = json.loads(files["index.json"])
    squares = [s for s in idx.get("squares", []) if str(s.get("id", "")).upper() == sq]
    if len(squares) != 1:
        raise SystemExit(f"refused: index.json lists {len(squares)} squares named {sq}")
    s0 = squares[0]
    stamp = re.sub(r"\D", "", str(idx.get("generated_utc") or s0.get("built_utc") or ""))[:12]
    if len(stamp) != 12:
        raise SystemExit("refused: index.json has no generated_utc to date the generation")
    gen = f"{stamp}-{run}"
    dest = root / "lidar" / "terrain" / sq / gen
    if dest.exists():
        raise SystemExit(f"refused: {dest} exists (generations are immutable)")
    total = sum(len(b) for b in files.values())
    if total > square_mb * 1e6:
        raise SystemExit(f"refused: {total:,} B is over the square's allowance of {square_mb} MB (lidar/README.md)")
    if lidar_bytes(root) + total > lidar_mb * 1e6:
        raise SystemExit(f"refused: the LiDAR line would reach {(lidar_bytes(root) + total) / 1e6:.1f} MB, over {lidar_mb} MB")
    listed = set((s0.get("tiles") or {}).keys())
    got = {re.sub(r"^[a-z0-9]{4}/", "", k).rsplit(".", 1)[0] for k in files if k.count("/") == 3}
    if listed and listed != got:
        raise SystemExit(f"refused: tiles in the tarball ({len(got)}) differ from index.json ({len(listed)})")
    sname = "sources.json" if "sources.json" in files else f"sources-{sq.lower()}.json"
    src = json.loads(files[sname]) if sname in files else {}
    years = sorted({int(y) for y in (s0.get("survey_years") or []) if str(y).isdigit()})
    manifest = {
        "schema": SCHEMA, "label": LABEL, "product": "terrain", "generation": gen, "square": sq,
        "source": {"repo": source_repo, "release": release, "run": str(run),
                   "manifest_sha256": hashlib.sha256(files["index.json"]).hexdigest(),
                   "tarball_sha256": hashlib.sha256(tarball.read_bytes()).hexdigest()},
        "inputs": [{"publisher": src.get("publisher") or "Environment Agency",
                    "product": src.get("product") or "LIDAR Composite DTM 1 m",
                    "licence": s0.get("licence") or src.get("licence") or "OGL-3.0",
                    "attribution": s0.get("attribution") or
                    "Contains Environment Agency information (c) Environment Agency and/or database right, OGL v3",
                    "decoded_sha256": None}],
        "survey": {"years": years,
                   "as_built_check": ("survey years " + f"{years[0]}-{years[-1]}" if years else
                                      "survey years vary (composite DTM; the source names none): not verified against "
                                      "today's site")},
        "encoding": {"format": s0.get("format"), "encoding": s0.get("encoding"), "vstep_m": s0.get("vstep_m"),
                     "zooms": s0.get("zooms"), "tiles_url": s0.get("tiles_url")},
        "files": {k: {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for k, b in sorted(files.items())},
    }
    for k, b in files.items():
        p = dest / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return {"generation": gen, "path": str(dest.relative_to(root)), "files": len(files), "bytes": total,
            "lidar_line_bytes": lidar_bytes(root)}


SITE_FILE = re.compile(r"^(height|ground|classes|preview)\.png$|^(manifest|towers)\.json$|^mesh\.glb$")
GEN_ID = re.compile(r"^\d{12}-\d+$")
SUB_LABEL = "estimated from LiDAR, not a survey"


def import_substations(src_root: Path, generation: str, source_repo: str, ref: str, root: Path,
                       allowance_mb: float = 5, lidar_mb: float = 300, with_mesh: bool = False,
                       source_commit: str | None = None) -> dict:
    """Copy one verified data-grid-gb lidar-substations generation (a checked-out folder) into
    lidar/substations/<generation>/. Every file is checked against the SHA-256 in its site manifest first; a site
    folder may hold only the known product files; nothing is written unless all of it checks out.
    mesh.glb is left out unless with_mesh (coordinator's ruling, 7 Dec 2026): Drone View draws the massing on a 2D canvas
    from height.png and ground.png, the meshes are for 3D viewers, and what is committed here stays in history for ever.
    Each file left out is named in the manifest's "omitted" list with its bytes, its SHA-256 (checked like the rest) and
    where it lives: the source repository, the commit when given (source_commit), the ref and the path."""
    if not GEN_ID.match(generation):
        raise SystemExit(f"refused: generation must look like 202612070303-47738562099, got {generation!r}")
    src = src_root / "lidar-substations" / generation
    if not (src / "index.json").is_file():
        raise SystemExit(f"refused: {src} has no index.json")
    dest = root / "lidar" / "substations" / generation
    if dest.exists():
        raise SystemExit(f"refused: {dest} exists (generations are immutable)")
    files: dict[str, bytes] = {}
    omitted: list[dict] = []
    inputs, years, sites = {}, set(), []
    for name in ("index.json", "run-report.json"):
        if (src / name).is_file():
            files[name] = (src / name).read_bytes()
    for d in sorted(p for p in src.iterdir() if p.is_dir()):
        if not re.fullmatch(r"[a-z0-9-]{1,64}", d.name):
            raise SystemExit(f"refused: unexpected folder {d.name!r}")
        mbytes = (d / "manifest.json").read_bytes()
        m = json.loads(mbytes)
        if m.get("label") != SUB_LABEL:
            raise SystemExit(f"refused: {d.name}: label missing or changed")
        for p in sorted(d.iterdir()):
            if not p.is_file() or not SITE_FILE.match(p.name):
                raise SystemExit(f"refused: unexpected file {d.name}/{p.name}")
            if p.name == "manifest.json":
                continue
            rec = m.get("files", {}).get(p.name)
            b = p.read_bytes()
            if not rec or hashlib.sha256(b).hexdigest() != rec["sha256"]:
                raise SystemExit(f"refused: {d.name}/{p.name} does not match its manifest")
            if p.name == "mesh.glb" and not with_mesh:
                omitted.append({"path": f"{d.name}/{p.name}", "bytes": len(b), "sha256": rec["sha256"],
                                "lives_in": {"repo": source_repo, "commit": source_commit, "ref": ref,
                                             "path": f"lidar-substations/{generation}/{d.name}/{p.name}"}})
                continue
            if len(b) > FILE_MAX:
                raise SystemExit(f"refused: {d.name}/{p.name} is over 50 MB")
            files[f"{d.name}/{p.name}"] = b
        files[f"{d.name}/manifest.json"] = mbytes
        sites.append(d.name)
        years.update(int(y) for y in (m.get("survey", {}).get("years") or []))
        for i in m.get("inputs", []):
            key = (i.get("source") or i.get("publisher") or "?", i.get("product") or "?", i.get("licence"))
            inputs[key] = {"publisher": key[0], "product": key[1], "licence": key[2] or "not stated",
                           "attribution": i.get("attribution") or "not stated", "decoded_sha256": None}
        fp = m.get("footprint", {})
        if fp.get("licence"):
            inputs[("footprints", fp.get("licence"), "")] = {"publisher": "OpenStreetMap contributors",
                                                             "product": "substation footprints", "licence": fp["licence"],
                                                             "attribution": fp.get("attribution") or "(c) OpenStreetMap contributors",
                                                             "decoded_sha256": None}
    if not sites:
        raise SystemExit("refused: the generation holds no site folder")
    total = sum(len(b) for b in files.values())
    if total > allowance_mb * 1e6:
        raise SystemExit(f"refused: {total:,} B is over the allowance of {allowance_mb} MB (lidar/README.md)")
    if lidar_bytes(root) + total > lidar_mb * 1e6:
        raise SystemExit("refused: the LiDAR line of docs/BUDGET.md would be passed")
    yrs = sorted(years)
    manifest = {
        "schema": SCHEMA, "label": LABEL, "product": "substations", "generation": generation, "sites": sites,
        "source": {"repo": source_repo, "ref": ref, "commit": source_commit, "run": generation.split("-", 1)[1],
                   "manifest_sha256": hashlib.sha256(files["index.json"]).hexdigest()},
        "inputs": list(inputs.values()),
        "survey": {"years": yrs, "as_built_check": ("survey years " + f"{yrs[0]}-{yrs[-1]}" if yrs else
                   "survey years not stated by the source: the current equipment geometry has not been verified")},
        "meshes": "included" if with_mesh else ("left out: Drone View draws the massing on a 2D canvas from height.png and ground.png; "
                                                "each mesh stays in the source repository, named below in omitted"),
        "omitted": omitted,
        "files": {k: {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for k, b in sorted(files.items())},
    }
    for k, b in files.items():
        p = dest / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return {"generation": generation, "path": str(dest.relative_to(root)), "sites": sites, "files": len(files),
            "bytes": total, "omitted": len(omitted), "omitted_bytes": sum(o["bytes"] for o in omitted),
            "lidar_line_bytes": lidar_bytes(root)}


def verify(gen_dir: Path) -> list[str]:
    """Every file in a generation folder against its manifest; extra or missing files are problems too."""
    m = json.loads((gen_dir / "manifest.json").read_text())
    probs = []
    if m.get("label") != LABEL or m.get("schema") != SCHEMA:
        probs.append("label or schema changed")
    present = {str(p.relative_to(gen_dir)) for p in gen_dir.rglob("*") if p.is_file() and p.name != "manifest.json"}
    for k, rec in m["files"].items():
        p = gen_dir / k
        if not p.is_file():
            probs.append(f"{k}: missing")
        elif hashlib.sha256(p.read_bytes()).hexdigest() != rec["sha256"]:
            probs.append(f"{k}: SHA-256 differs")
    for k in sorted(present - set(m["files"])):
        probs.append(f"{k}: not in the manifest")
    return probs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("import")
    i.add_argument("--tarball", type=Path, required=True); i.add_argument("--square", required=True)
    i.add_argument("--source-repo", required=True); i.add_argument("--release", required=True)
    i.add_argument("--run", required=True); i.add_argument("--root", type=Path, default=Path("."))
    i.add_argument("--square-mb", type=float, default=20); i.add_argument("--lidar-mb", type=float, default=300)
    sb = sub.add_parser("substations")
    sb.add_argument("--src-root", type=Path, required=True); sb.add_argument("--generation", required=True)
    sb.add_argument("--source-repo", default="Ventusltd/data-grid-gb"); sb.add_argument("--ref", default="main")
    sb.add_argument("--root", type=Path, default=Path(".")); sb.add_argument("--allowance-mb", type=float, default=5)
    sb.add_argument("--lidar-mb", type=float, default=300)
    sb.add_argument("--with-mesh", action="store_true", help="also copy mesh.glb (left out by default)")
    sb.add_argument("--no-mesh", action="store_true", help="the default; kept so older calls still work")
    sb.add_argument("--source-commit", default=None, help="the source commit the generation was read at (recorded)")
    v = sub.add_parser("verify"); v.add_argument("dirs", type=Path, nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "substations":
        if a.with_mesh and a.no_mesh:
            raise SystemExit("refused: --with-mesh and --no-mesh together")
        if a.source_commit is not None and not re.fullmatch(r"[0-9a-f]{40}", a.source_commit):
            raise SystemExit("refused: --source-commit must be a full 40-character commit")
        r = import_substations(a.src_root, a.generation, a.source_repo, a.ref, a.root, a.allowance_mb, a.lidar_mb,
                               with_mesh=a.with_mesh, source_commit=a.source_commit)
        print(json.dumps(r))
        return 0
    if a.cmd == "import":
        r = import_square(a.tarball, a.square, a.source_repo, a.release, a.run, a.root, a.square_mb, a.lidar_mb)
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
