import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.sfm import reuse_colmap


def make_model(path, gauge=None):
    path.mkdir(parents=True)
    for name in reuse_colmap.REQUIRED:
        (path / name).write_bytes(b"12345678" + name.encode())
    if gauge is not None:
        (path / "gauge.txt").write_text(gauge)


def run_import(source, out):
    argv = ["reuse_colmap.py", "--source", str(source), "--output-dir", str(out)]
    with mock.patch("sys.argv", argv), mock.patch.object(reuse_colmap, "validate_sparse"):
        reuse_colmap.main()


class ReuseColmapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_gauge_detection(self):
        make_model(self.root / "a", "oriented 1\nmetric 1\n")
        make_model(self.root / "b", "metric 0\n")
        make_model(self.root / "c")
        self.assertTrue(reuse_colmap.gauge_is_metric(self.root / "a"))
        self.assertFalse(reuse_colmap.gauge_is_metric(self.root / "b"))
        self.assertFalse(reuse_colmap.gauge_is_metric(self.root / "c"))

    def test_metric_model_is_imported_as_georeferenced(self):
        make_model(self.root / "src", "metric 1\norigin_lat 48\n")
        out = self.root / "out"
        run_import(self.root / "src", out)
        self.assertTrue((out / "sfm/sparse/0/images.bin").is_file())
        self.assertTrue((out / "georef/0/gauge.txt").is_file())
        self.assertEqual(json.loads((out / "georef/0/georef_stats.json").read_text())["status"], "georeferenced")
        self.assertEqual((out / ".georef_mode").read_text().strip(), "reuse")

    def test_model_without_gauge_stays_to_georeference(self):
        make_model(self.root / "src")
        out = self.root / "out"
        run_import(self.root / "src", out)
        self.assertTrue((out / "sfm/sparse/0/images.bin").is_file())
        self.assertFalse((out / "georef").exists())
        self.assertFalse((out / ".georef_reused").exists())

    def test_changed_source_requires_new_output_dir(self):
        make_model(self.root / "src")
        out = self.root / "out"
        run_import(self.root / "src", out)
        (self.root / "src/points3D.bin").write_bytes(b"87654321x")
        with self.assertRaises(SystemExit):
            run_import(self.root / "src", out)

    def test_block_directory_is_refused(self):
        (self.root / "src/block_000").mkdir(parents=True)
        with self.assertRaises(SystemExit) as ctx:
            reuse_colmap.check_source(self.root / "src")
        self.assertIn("bloc", str(ctx.exception))


class MasksPolicyTest(unittest.TestCase):
    def test_sfm_masks_ignored_with_sfm_colmap_dir(self):
        from tools.masks import masks
        env = {"SFM_MASKS": "on", "TRAIN_MASKS": "off", "SFM_COLMAP_DIR": "/x"}
        with mock.patch.dict("os.environ", env):
            self.assertIsNone(masks.policies()["SFM_MASKS"])


if __name__ == "__main__":
    unittest.main()
