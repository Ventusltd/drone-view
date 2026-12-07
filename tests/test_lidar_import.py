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


if __name__ == "__main__":
    unittest.main()
