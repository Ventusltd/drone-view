"""Offline tests of tools/site_imagery_import.py on a synthetic site-imagery artifact (no network, standard library)."""
import hashlib, io, json, math, struct, sys, tempfile, unittest, zipfile, zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import site_imagery_import as si  # noqa: E402

BNG = [491820.0, 408020.0, 496820.0, 413020.0]
WGS = [-0.6150, 53.5760, -0.5380, 53.6220]
CREDIT = "Contains modified Copernicus Sentinel data %s"


def png(w, h):
    raw = b"".join(b"\x00" + b"\x00" * (4 * w) for _ in range(h))
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return si.PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def tile_in_box(z):
    lon, lat = (WGS[0] + WGS[2]) / 2, (WGS[1] + WGS[3]) / 2
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def view(vid, kind, title, date, files, credit=None, source=None, date_kind="capture", newer=None):
    return {"id": vid, "title": title, "state": "available", "how": "", "kind": kind, "date": date, "date_kind": date_kind,
            "source": source or {}, "licence": "Copernicus Sentinel data terms", "credit": credit, "live": False,
            "files": files, "newer_than_basemap": newer, "notes": []}


def site_files(sid="repd-6557", mutate=None):
    x, y = tile_in_box(14)
    files = {
        "s2/s2-20261203.png": png(500, 500),
        "s2/s2-20251128.png": png(500, 500),
        "tiles/s2-20261203/14/%d/%d.png" % (x, y): png(256, 256),
        "s2/change-20251128-20261203.png": png(500, 500),
        "s1/radar-20261206.png": png(500, 500),
        "s1/water-estimate-20261206.png": png(500, 500),
        "flood/flood-zones.geojson": json.dumps({"type": "FeatureCollection", "features": []}).encode(),
        "flood/flood-snapshot.json": json.dumps({"retrieved_utc": "2026-12-07T03:21:00Z", "label": "EA ... as of 2026-12-07T03:21:00Z; not live"}).encode(),
    }
    views = [
        view("site:%s:s2:2026-12-03" % sid, "optical", "Sentinel-2 true colour, captured 3 Dec 2026 (10 m), newer than the basemap",
             "2026-12-03", ["s2/s2-20261203.png", "tiles/s2-20261203/14/%d/%d.png" % (x, y)], CREDIT % 2026,
             {"item": "S2C_T30UXE_20261203T112359_L2A"}, newer=True),
        view("site:%s:s2:2025-11-28" % sid, "optical", "Sentinel-2 true colour, captured 28 Nov 2025 (10 m), newer than the basemap",
             "2025-11-28", ["s2/s2-20251128.png"], CREDIT % 2025, {"item": "S2B_T30UXE_20251128T112349_L2A"}, newer=True),
        view("site:%s:change:2025-11-28:2026-12-03" % sid, "change",
             "Change in vegetation index, 28 Nov 2025 to 3 Dec 2026 (simple NDVI difference, not a classification)",
             "2026-12-03", ["s2/change-20251128-20261203.png"], CREDIT % "2025-2026",
             {"newer": "S2C_T30UXE_20261203T112359_L2A", "earlier": "S2B_T30UXE_20251128T112349_L2A"},
             date_kind="capture pair; earlier 2025-11-28", newer=True),
        view("site:%s:s1:2026-12-06" % sid, "radar", "Sentinel-1 radar (VV), captured 6 Dec 2026; sees through cloud", "2026-12-06",
             ["s1/radar-20261206.png"], CREDIT % 2026, {"item": "S1C_IW_GRDH_1SDV_20261206T174028_20261206T174053_010657_015508_rtc"}),
        view("site:%s:s1water:2026-12-06" % sid, "radar-water", "Possible standing water from radar, 6 Dec 2026 (an estimate)",
             "2026-12-06", ["s1/water-estimate-20261206.png"], CREDIT % 2026,
             {"item": "S1C_IW_GRDH_1SDV_20261206T174028_20261206T174053_010657_015508_rtc"}),
        dict(view("site:%s:floodzones" % sid, "flood-zones", "Environment Agency flood zones (planning context, not an event): 0 areas in the box",
                  "2026-12-07", ["flood/flood-zones.geojson"], "Environment Agency", date_kind="retrieved"), licence="OGL v3"),
        dict(view("site:%s:basemap" % sid, "basemap", "Esri World Imagery basemap, captured 13 Jun 2025", "2025-06-13", [],
                  "Esri"), licence="Esri terms of use"),
    ]
    man = {"schema": si.SRC_SCHEMA, "generated_utc": "2026-12-07T03:21:00Z", "not_live": True,
           "label": "Dated pictures of a 5 x 5 km box; not live; not a survey",
           "site": {"id": sid, "repd_ref": "6557", "name": "Little Crow Solar Park"},
           "box": {"bounds_bng": BNG, "bounds_wgs84": WGS}, "basemap": {"newest_capture": "2025-06-13"}, "views": views}
    if mutate:
        mutate(files, man)
    man.setdefault("files", {k: {"sha256": hashlib.sha256(b).hexdigest(), "bytes": len(b)} for k, b in files.items()})
    files["manifest.json"] = json.dumps(man, indent=1, sort_keys=True).encode()
    return files


def artifact(mutate=None, after=None):
    sf = site_files(mutate=mutate)
    idx = {"schema": si.SRC_INDEX_SCHEMA, "generated_utc": "2026-12-07T03:25:02Z", "not_live": True,
           "sites": [{"id": "repd-6557", "manifest": "repd-6557/manifest.json",
                      "manifest_sha256": hashlib.sha256(sf["manifest.json"]).hexdigest()}]}
    out = {"index.json": json.dumps(idx).encode(), "run-report.json": b"{}"}
    out.update({"repd-6557/" + k: b for k, b in sf.items()})
    if after:
        after(out)
    return out


def zipped(files, d):
    p = Path(d) / "a.zip"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for k, b in files.items():
            z.writestr(k, b)
    return p


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def refused(self, files, pattern):
        with self.assertRaises(SystemExit) as c:
            si.import_generation(files, "123", self.root)
        self.assertRegex(str(c.exception), pattern)
        self.assertFalse((self.root / "imagery").exists(), "nothing may be written when an import is refused")

    def test_good_artifact_imports_and_verifies(self):
        z = zipped(artifact(), self.tmp.name)
        files = si.read_zip(z, 10 ** 8)
        r = si.import_generation(files, "123", self.root, head_sha="abc", artifact={"zip_sha256": si.sha(z.read_bytes())})
        self.assertEqual(r["generation"], "202612070325-123")
        gen = self.root / r["path"]
        self.assertEqual(si.verify(gen), [])
        m = json.loads((gen / "import.json").read_text())
        self.assertTrue(m["not_live"])
        self.assertEqual(m["sites"][0]["manifest_sha256"], hashlib.sha256((gen / "repd-6557/manifest.json").read_bytes()).hexdigest())
        self.assertIn("measured", m["sites"][0]["views"][0]["provenance"])
        self.assertEqual(set(m["files"]), {k for k in files})

    def test_verify_catches_a_changed_byte_and_an_extra_file(self):
        r = si.import_generation(artifact(), "123", self.root)
        gen = self.root / r["path"]
        p = gen / "repd-6557/s1/radar-20261206.png"
        b = bytearray(p.read_bytes()); b[-1] ^= 1; p.write_bytes(bytes(b))
        self.assertTrue(any("SHA-256" in x for x in si.verify(gen)))
        p.write_bytes(bytes(b[:-1]) + bytes([b[-1] ^ 1]))
        (gen / "repd-6557/extra.txt").write_text("x")
        self.assertTrue(any("not in import.json" in x for x in si.verify(gen)))

    def test_generations_are_immutable(self):
        si.import_generation(artifact(), "123", self.root)
        with self.assertRaises(SystemExit) as c:
            si.import_generation(artifact(), "123", self.root)
        self.assertIn("immutable", str(c.exception))

    def test_esri_bytes_and_unknown_members_are_refused(self):
        self.refused(artifact(after=lambda o: o.update({"repd-6557/wayback/1.png": png(256, 256)})), "unexpected member")
        self.refused(artifact(after=lambda o: o.update({"repd-6557/../x.png": b"x"})), "unsafe member")
        self.refused(artifact(after=lambda o: o.update({"/etc/x": b"x"})), "unsafe member")

    def test_a_file_that_differs_from_its_manifest_is_refused(self):
        def flip(o):
            o["repd-6557/s2/s2-20261203.png"] = png(500, 499)
        self.refused(artifact(after=flip), "SHA-256 or size differs")

    def test_a_tile_outside_the_box_is_refused(self):
        def far(files, man):
            files["tiles/s2-20261203/14/1/1.png"] = png(256, 256)
        self.refused(artifact(mutate=far), "outside the 5 x 5 km box")

    def test_the_copernicus_line_and_its_year_are_required(self):
        def drop(files, man):
            man["views"][0]["credit"] = "Copernicus"
        self.refused(artifact(mutate=drop), "Contains modified Copernicus Sentinel data")

        def wrong_year(files, man):
            man["views"][2]["credit"] = CREDIT % 2026
        self.refused(artifact(mutate=wrong_year), "does not match its capture year")

    def test_capture_date_must_match_scene_id_and_title(self):
        def bad_id(files, man):
            man["views"][0]["source"]["item"] = "S2C_T30UXE_20261201T112359_L2A"
        self.refused(artifact(mutate=bad_id), "differ from its scene ids")

        def bad_title(files, man):
            man["views"][3]["title"] = "Sentinel-1 radar (VV); sees through cloud"
        self.refused(artifact(mutate=bad_title), "title does not say its capture date")

    def test_newer_than_basemap_needs_proof_and_live_is_refused(self):
        def claim(files, man):
            man["basemap"]["newest_capture"] = "2026-12-05"
        self.refused(artifact(mutate=claim), "claims newer than the basemap")

        def live(files, man):
            man["views"][1]["live"] = True
        self.refused(artifact(mutate=live), "not marked live: false")

    def test_index_must_name_the_manifest_sha(self):
        def stale(o):
            idx = json.loads(o["index.json"]); idx["sites"][0]["manifest_sha256"] = "0" * 64
            o["index.json"] = json.dumps(idx).encode()
        self.refused(artifact(after=stale), "manifest SHA-256 differs")

    def test_png_sizes_follow_the_box_grid(self):
        def small(files, man):
            files["s1/radar-20261206.png"] = png(100, 100)
        self.refused(artifact(mutate=small), "expected 500x500")

    def test_budgets(self):
        with self.assertRaises(SystemExit) as c:
            si.import_generation(artifact(), "123", self.root, site_mb=0.001)
        self.assertIn("a site may be", str(c.exception))
        (self.root / "imagery").mkdir()
        (self.root / "imagery" / "old.bin").write_bytes(b"\0" * 2_000_000)
        with self.assertRaises(SystemExit) as c:
            si.import_generation(artifact(), "123", self.root, imagery_mb=2)
        self.assertIn("site imagery line", str(c.exception))

    def test_cli_checks_the_artifact_digest(self):
        z = zipped(artifact(), self.tmp.name)
        with self.assertRaises(SystemExit) as c:
            si.main(["import", "--zip", str(z), "--run", "123", "--root", str(self.root), "--artifact-digest", "sha256:" + "0" * 64])
        self.assertIn("not the artifact digest", str(c.exception))
        self.assertEqual(si.main(["import", "--zip", str(z), "--run", "123", "--root", str(self.root),
                                  "--artifact-digest", "sha256:" + si.sha(z.read_bytes())]), 0)
        gen = next((self.root / "imagery" / "sites").iterdir())
        self.assertEqual(si.main(["verify", str(gen)]), 0)


if __name__ == "__main__":
    unittest.main()
