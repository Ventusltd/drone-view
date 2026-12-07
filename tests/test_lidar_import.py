"""Offline tests for tools/lidar_import.py on synthetic tarballs (no network). Run: python -m unittest discover -s tests -v"""
from __future__ import annotations

import io, json, sys, tarfile, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import lidar_import as li  # noqa: E402


def tarball(path: Path, members: dict[str, bytes], dirs=("lidar",)):
    with tarfile.open(path, "w:gz") as t:
        for d in dirs:
            ti = tarfile.TarInfo(d); ti.type = tarfile.DIRTYPE; t.addfile(ti)
        for name, data in members.items():
            ti = tarfile.TarInfo(name); ti.size = len(data); t.addfile(ti, io.BytesIO(data))


def index(tiles, **extra):
    return json.dumps({"schema": "cosmic.lidar-index.v1", "generated_utc": "2026-12-07T01:05:20Z", "squares": [dict(
        id="TR06", tiles={k: 10 for k in tiles}, tiles_url="tr06/{z}/{x}/{y}.png", format="png", encoding="terrarium",
        zooms=[16], licence="OGL-3.0", attribution="Contains Environment Agency information (c) EA, OGL v3", **extra)]}).encode()


GOOD_TILES = ["16/1/2", "16/1/3"]


def good(td: Path, **extra) -> Path:
    t = td / "t.tar.gz"
    m = {"lidar/index.json": index(GOOD_TILES, **extra), "lidar/sources.json": b'{"product": "LIDAR Composite DTM 1 m"}'}
    m.update({f"lidar/tr06/{k}.png": b"\x89PNG" + k.encode() for k in GOOD_TILES})
    tarball(t, m)
    return t


class TestImport(unittest.TestCase):
    def run_import(self, td, t, **kw):
        return li.import_square(t, "TR06", "Ventusltd/cosmic", "lidar-tr06", "47726047913", td, **kw)

    def test_import_writes_generation_and_manifest_that_verifies(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            r = self.run_import(td, good(td))
            self.assertEqual(r["generation"], "202612070105-47726047913")
            g = td / r["path"]
            m = json.loads((g / "manifest.json").read_text())
            self.assertEqual(m["label"], li.LABEL)
            self.assertEqual(sorted(m["files"]), ["index.json", "sources.json", "tr06/16/1/2.png", "tr06/16/1/3.png"])
            self.assertEqual(m["survey"]["years"], [])
            self.assertIn("survey years vary", m["survey"]["as_built_check"])
            self.assertIn("not verified against today's site", m["survey"]["as_built_check"])
            self.assertEqual(li.verify(g), [])
            (g / "tr06/16/1/2.png").write_bytes(b"changed")
            (g / "extra.txt").write_text("x")
            probs = li.verify(g)
            self.assertTrue(any("SHA-256 differs" in p for p in probs) and any("not in the manifest" in p for p in probs))

    def test_accepts_what_lidar_tr06_publishes(self):
        """The real tarball (cosmic run 47726047913) also carries probe.json and sources-tr06.json."""
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            t = td / "t.tar.gz"
            m = {"lidar/index.json": index(GOOD_TILES), "lidar/probe.json": b"{}",
                 "lidar/sources-tr06.json": b'{"publisher": "Environment Agency", "product": "LIDAR Composite DTM, 1 m"}'}
            m.update({f"lidar/tr06/{k}.png": b"\x89PNG" + k.encode() for k in GOOD_TILES})
            tarball(t, m)
            r = self.run_import(td, t)
            g = td / r["path"]
            man = json.loads((g / "manifest.json").read_text())
            self.assertIn("probe.json", man["files"]); self.assertIn("sources-tr06.json", man["files"])
            self.assertEqual(man["inputs"][0]["product"], "LIDAR Composite DTM, 1 m")
            self.assertEqual(li.verify(g), [])

    def test_years_from_the_index_never_invented(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            r = self.run_import(td, good(td, survey_years=[2019, 2017]))
            m = json.loads((td / r["path"] / "manifest.json").read_text())
            self.assertEqual(m["survey"]["years"], [2017, 2019])

    def test_generation_is_immutable(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            t = good(td)
            self.run_import(td, t)
            with self.assertRaises(SystemExit):
                self.run_import(td, t)

    def test_refuses_unsafe_or_unexpected_members(self):
        for bad in ({"../evil.png": b"x"}, {"/abs.png": b"x"}, {"lidar/../../evil.json": b"x"},
                    {"lidar/tr06/16/1/2.laz": b"x"}, {"README.md": b"x"}):
            with tempfile.TemporaryDirectory() as td:
                td = Path(td)
                t = td / "t.tar.gz"
                m = {"lidar/index.json": index([])}
                m.update(bad)
                tarball(t, m)
                with self.assertRaises(SystemExit, msg=str(bad)):
                    self.run_import(td, t)
                self.assertFalse((td / "lidar").exists(), "nothing may be written when a tarball is refused")

    def test_budgets(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            with self.assertRaises(SystemExit):
                self.run_import(td, good(td), square_mb=0.000001)
            with self.assertRaises(SystemExit):
                self.run_import(td, good(td), lidar_mb=0.000001)

    def test_tiles_must_match_the_index(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            t = td / "t.tar.gz"
            tarball(t, {"lidar/index.json": index(GOOD_TILES), "lidar/tr06/16/1/2.png": b"x"})
            with self.assertRaises(SystemExit):
                self.run_import(td, t)


def sub_generation(root: Path, gen="202612070303-47738562099", tamper=False, extra=None):
    """A small data-grid-gb lidar-substations generation: two sites with their product files and manifests."""
    import hashlib
    g = root / "lidar-substations" / gen
    for site in ("cleve-hill", "thorpe-marsh"):
        d = g / site
        d.mkdir(parents=True)
        files = {"height.png": b"\x89PNG h" + site.encode(), "ground.png": b"\x89PNG g", "classes.png": b"\x89PNG c",
                 "preview.png": b"\x89PNG p", "mesh.glb": b"glTF" + b"\0" * 100, "towers.json": b"{}"}
        for k, b in files.items():
            (d / k).write_bytes(b)
        m = {"label": li.SUB_LABEL, "files": {k: {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for k, b in files.items()},
             "survey": {"years": []}, "footprint": {"licence": "ODbL-1.0", "attribution": "(c) OpenStreetMap contributors"},
             "inputs": [{"source": "Environment Agency", "product": "LIDAR Composite DTM 1 m", "licence": "OGL-3.0",
                         "attribution": "Contains Environment Agency information"}]}
        (d / "manifest.json").write_text(json.dumps(m))
    (g / "index.json").write_text('{"sites": []}')
    (g / "run-report.json").write_text('{"requests_per_host": {"data.source.coop": 16}}')
    if tamper:
        (g / "cleve-hill" / "height.png").write_bytes(b"changed")
    if extra:
        (g / "cleve-hill" / extra).write_bytes(b"x")
    return g


class TestSubstations(unittest.TestCase):
    def test_import_verify_and_licences(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); src = td / "src"; out = td / "out"; out.mkdir()
            sub_generation(src)
            r = li.import_substations(src, "202612070303-47738562099", "Ventusltd/data-grid-gb", "main", out)
            g = out / r["path"]
            self.assertEqual(r["sites"], ["cleve-hill", "thorpe-marsh"])
            m = json.loads((g / "manifest.json").read_text())
            self.assertEqual(m["product"], "substations")
            self.assertIn("not been verified", m["survey"]["as_built_check"])
            self.assertEqual(sorted(i["licence"] for i in m["inputs"]), ["ODbL-1.0", "OGL-3.0"])
            self.assertEqual(li.verify(g), [])

    def test_meshes_left_out_by_default_and_named_where_they_live(self):
        import hashlib
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); src = td / "src"; out = td / "out"; out.mkdir()
            sub_generation(src)
            commit = "a" * 40
            r = li.import_substations(src, "202612070303-47738562099", "Ventusltd/data-grid-gb", "main", out, source_commit=commit)
            g = out / r["path"]
            m = json.loads((g / "manifest.json").read_text())
            self.assertFalse(any(k.endswith("mesh.glb") for k in m["files"]))
            self.assertFalse(any(p.name == "mesh.glb" for p in g.rglob("*")))
            self.assertTrue(m["meshes"].startswith("left out"))
            mesh = b"glTF" + b"\0" * 100
            self.assertEqual(m["omitted"], [
                {"path": f"{s}/mesh.glb", "bytes": len(mesh), "sha256": hashlib.sha256(mesh).hexdigest(),
                 "lives_in": {"repo": "Ventusltd/data-grid-gb", "commit": commit, "ref": "main",
                              "path": f"lidar-substations/202612070303-47738562099/{s}/mesh.glb"}} for s in ("cleve-hill", "thorpe-marsh")])
            self.assertEqual(m["source"]["commit"], commit)
            self.assertEqual((r["omitted"], r["omitted_bytes"]), (2, 2 * len(mesh)))
            self.assertEqual(li.verify(g), [])

    def test_with_mesh_copies_them(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); src = td / "src"; out = td / "out"; out.mkdir()
            sub_generation(src)
            r = li.import_substations(src, "202612070303-47738562099", "x", "main", out, with_mesh=True)
            m = json.loads((out / r["path"] / "manifest.json").read_text())
            self.assertIn("cleve-hill/mesh.glb", m["files"])
            self.assertEqual(m["omitted"], [])
            self.assertEqual(li.verify(out / r["path"]), [])

    def test_cli_flags(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); src = td / "src"; out = td / "out"; out.mkdir()
            sub_generation(src)
            base = ["substations", "--src-root", str(src), "--generation", "202612070303-47738562099", "--root", str(out)]
            with self.assertRaises(SystemExit):
                li.main(base + ["--with-mesh", "--no-mesh"])
            with self.assertRaises(SystemExit):
                li.main(base + ["--source-commit", "main"])
            self.assertFalse((out / "lidar").exists())
            self.assertEqual(li.main(base + ["--no-mesh", "--source-commit", "b" * 40]), 0)
            m = json.loads((out / "lidar" / "substations" / "202612070303-47738562099" / "manifest.json").read_text())
            self.assertEqual(len(m["omitted"]), 2)

    def test_refuses_tampered_or_unexpected_files_and_writes_nothing(self):
        for kw in ({"tamper": True}, {"extra": "notes.txt"}, {"extra": "points.laz"}):
            with tempfile.TemporaryDirectory() as td:
                td = Path(td); src = td / "src"; out = td / "out"; out.mkdir()
                sub_generation(src, **kw)
                with self.assertRaises(SystemExit, msg=str(kw)):
                    li.import_substations(src, "202612070303-47738562099", "x", "main", out)
                self.assertFalse((out / "lidar").exists())

    def test_generation_name_and_immutability(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); src = td / "src"; out = td / "out"; out.mkdir()
            sub_generation(src)
            with self.assertRaises(SystemExit):
                li.import_substations(src, "../evil", "x", "main", out)
            li.import_substations(src, "202612070303-47738562099", "x", "main", out)
            with self.assertRaises(SystemExit):
                li.import_substations(src, "202612070303-47738562099", "x", "main", out)


if __name__ == "__main__":
    unittest.main()
