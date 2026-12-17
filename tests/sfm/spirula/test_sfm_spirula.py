import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[3] / "tools/sfm/spirula/sfm_spirula.sh"


class SfmRecoveryTest(unittest.TestCase):
    def test_recovery_requires_new_readable_nonempty_files_and_sigsegv(self):
        for kind, status, previous, expected in (
            ("valid", 139, False, 0),
            ("missing", 139, False, 139),
            ("truncated", 139, False, 139),
            ("empty", 139, False, 139),
            ("valid", 139, True, 139),
            ("valid", 3, False, 0),
            ("valid", 4, False, 4),
        ):
            with self.subTest(kind=kind, status=status, previous=previous):
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    images = root / "images"
                    images.mkdir()
                    (images / "a.jpg").write_bytes(b"image")
                    output = root / "sfm"
                    if previous:
                        sparse = output / "sparse" / "0"
                        sparse.mkdir(parents=True)
                        (sparse / "images.bin").write_bytes(b"old")
                    spirula = root / "spirula"
                    spirula.write_text(
                        f"#!{sys.executable}\n"
                        "import pathlib, struct, sys\n"
                        "p = pathlib.Path(sys.argv[sys.argv.index('--output')+1])/'sparse'/'0'\n"
                        "p.mkdir(parents=True, exist_ok=True)\n"
                        "pack = struct.pack\n"
                        "p.joinpath('cameras.bin').write_bytes(pack('<QIiQQ3d',1,1,0,100,100,50,50,50))\n"
                        "p.joinpath('images.bin').write_bytes(pack('<QI7dI',1,1,1,0,0,0,0,0,0,1)+b'a.jpg\\0'+pack('<Q',0))\n"
                        "p.joinpath('points3D.bin').write_bytes(pack('<QQdddBBBdQ',1,1,0,0,1,1,2,3,0.1,0))\n"
                        f"kind = {kind!r}\n"
                        "if kind == 'missing': p.joinpath('points3D.bin').unlink()\n"
                        "if kind == 'truncated': p.joinpath('images.bin').write_bytes(pack('<Q',1))\n"
                        "if kind == 'empty': p.joinpath('points3D.bin').write_bytes(pack('<Q',0))\n"
                        f"sys.exit({status})\n"
                    )
                    spirula.chmod(0o755)
                    result = subprocess.run(
                        ["bash", str(SCRIPT), "--spirula-bin", str(spirula),
                         "--dataset", str(images), "--output-dir", str(output)],
                        env=dict(os.environ, PYTHON_BIN=sys.executable, PREPARE="false"),
                        capture_output=True, text=True, timeout=30,
                    )
                    self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                    if expected == 0 and status == 139:
                        self.assertIn("Poursuite avec ce modèle", result.stderr)
                        self.assertIn("1 caméras, 1 images, 1 points", result.stdout)
                    elif expected == 0:
                        self.assertIn("Modèle(s) partiel(s) écrit(s) (code 3)", result.stderr)

    def test_panoramax_360_dataset_uses_equirectangular_and_refuses_opencv_override(self):
        for extra, expected in (([], "equirectangular"), (["--camera-model", "opencv"], None)):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "images").mkdir()
                (root / "metadata").mkdir()
                (root / "images" / "p.jpg").write_bytes(
                    b"\xff\xd8\xff\xc0" + (11).to_bytes(2, "big") + b"\x08" + (1024).to_bytes(2, "big")
                    + (2048).to_bytes(2, "big") + b"\x01\x01\x11\x00" + b"\xff\xd9"
                )
                feature = {"feature": {"properties": {"type": "equirectangular"}}}
                (root / "metadata" / "p.json").write_text(json.dumps(feature))
                spirula = root / "spirula"
                spirula.write_text("#!/bin/sh\n")
                spirula.chmod(0o755)
                result = subprocess.run(
                    ["bash", str(SCRIPT), "--preset", "panoramax", "--spirula-bin", str(spirula),
                     "--dataset", str(root), "--output-dir", str(root / "sfm"), "--dry-run", *extra],
                    env=dict(os.environ, PYTHON_BIN=sys.executable),
                    capture_output=True, text=True, timeout=30,
                )
                if expected is None:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("Images 360 détectées", result.stderr)
                    continue
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"--camera-model {expected}", result.stdout)
                self.assertNotIn("--focal", result.stdout)

    def test_individual_preset_sets_gps_pairs_without_preparing_images(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "images").mkdir()
            spirula = root / "spirula"
            spirula.write_text("#!/bin/sh\n")
            spirula.chmod(0o755)
            result = subprocess.run(
                ["bash", str(SCRIPT), "--preset", "individual", "--spirula-bin", str(spirula),
                 "--dataset", str(root), "--output-dir", str(root / "sfm"), "--dry-run"],
                env=dict(os.environ, PYTHON_BIN=sys.executable),
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--sensor-pairs", result.stdout)
            self.assertIn("--sensor-pair-radius 30", result.stdout)
            self.assertNotIn("--prepare", result.stdout)

    def test_gps_pair_filter_works_on_images_without_preparation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "images").mkdir()
            (root / "images" / "a.jpg").touch()
            (root / "metadata").mkdir()
            spirula = root / "spirula"
            spirula.write_text("#!/bin/sh\n")
            spirula.chmod(0o755)
            result = subprocess.run(
                ["bash", str(SCRIPT), "--no-prepare", "--spirula-bin", str(spirula),
                 "--dataset", str(root / "images"), "--output-dir", str(root / "sfm"),
                 "--max-distance", "30", "--pairs", "auto", "--metadata-dir", str(root / "metadata"), "--dry-run"],
                env=dict(os.environ, PYTHON_BIN=sys.executable),
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("sfm_filter_matches_gps.py", result.stdout)
            self.assertIn(f"sfm extract {root / 'images'}", result.stdout)


class MetricPositionsFormatTest(unittest.TestCase):
    """Sortie de gps_to_metric_positions.py : `image X Y Z` par ligne, 4 champs, noms uniques."""

    def test_converter_output_matches_spirula_metric_positions_format(self):
        converter = Path(__file__).resolve().parents[3] / "tools/sfm/spirula/gps_to_metric_positions.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = root / "panoramas"
            images.mkdir()
            for index in (29020, 29021):
                (images / f"stream_00001-000000_01819_00{index}.jpg").touch()
            (root / "events.txt").write_text("29020 290762.3325332\n29021 290762.6658735\n")
            (root / "traj.pos").write_text(
                "290762.3325 48.880204272 2.351204386 54.294 0 0 0 0 0 0 0 0 0\n"
                "290762.6659 48.880204265 2.351204295 54.294 0 0 0 0 0 0 0 0 0\n"
                "290762.9992 48.880204268 2.351204239 54.294 0 0 0 0 0 0 0 0 0\n"
            )
            output = root / "SFM_SP_POSITIONS.txt"
            result = subprocess.run(
                [sys.executable, str(converter), "--events", str(root / "events.txt"),
                 "--pos", str(root / "traj.pos"), "--images-dir", str(images),
                 "--output", str(output)],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = [line.split() for line in output.read_text().splitlines()
                    if line.strip() and not line.lstrip().startswith("#")]
            self.assertEqual(len(rows), 2)
            self.assertEqual(len({row[0] for row in rows}), len(rows))
            for row in rows:
                self.assertEqual(len(row), 4, row)
                self.assertTrue(row[0].endswith(".jpg"))
                for value in row[1:]:
                    float(value)
            origin = {line.split()[1]: float(line.split()[2])
                      for line in output.read_text().splitlines() if line.startswith("# origin_")}
            self.assertAlmostEqual(origin["origin_lat"], (48.880204272 + 48.880204265) / 2, places=8)
            self.assertAlmostEqual(origin["origin_lon"], (2.351204386 + 2.351204295) / 2, places=8)

    def test_gauge_written_by_converter_passes_check_and_rejects_wrong_origin(self):
        converter = Path(__file__).resolve().parents[3] / "tools/sfm/spirula/gps_to_metric_positions.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = root / "panoramas"
            images.mkdir()
            (images / "stream_00001-000000_01819_0029020.jpg").touch()
            (root / "events.txt").write_text("29020 290762.3325332\n")
            (root / "traj.pos").write_text("290762.3325 48.880204272 2.351204386 54.294 0 0 0\n"
                                           "290762.9992 48.880204268 2.351204239 54.294 0 0 0\n")
            output = root / "SFM_SP_POSITIONS.txt"
            gauge = root / "gauge.txt"
            base = [sys.executable, str(converter), "--events", str(root / "events.txt"),
                    "--pos", str(root / "traj.pos"), "--images-dir", str(images), "--output", str(output)]
            written = subprocess.run(base + ["--gauge", str(gauge)], capture_output=True, text=True)
            self.assertEqual(written.returncode, 0, written.stderr)
            check = [sys.executable, str(converter), "--check-gauge", str(gauge), "--output", str(output)]
            self.assertEqual(subprocess.run(check, capture_output=True, text=True).returncode, 0)

            gauge.write_text(gauge.read_text().replace("origin_lat ", "origin_lat 1"))
            rejected = subprocess.run(check, capture_output=True, text=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("origine lat/lon", rejected.stderr)


    def test_enu_matches_spirula_ecef_frame(self):
        """Valeurs issues de enuFromGeodetic (Spirula) ; l'ancienne approximation s'écartait de ~1 m."""
        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/sfm/spirula"))
        try:
            import gps_to_metric_positions as converter_module
        finally:
            sys.path.pop(0)
        origin = (48.880204, 2.351204, 54.3)
        east, north, up = converter_module.to_enu(48.89204, 2.351204, 54.3, origin)
        self.assertAlmostEqual(east, 0.0, places=6)
        self.assertAlmostEqual(north, 1316.2635456, places=3)
        self.assertAlmostEqual(up, -0.1359550466, places=3)


if __name__ == "__main__":
    unittest.main()
