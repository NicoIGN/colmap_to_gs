import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/libs/python"))
import splat_metadata


class SplatMetadataTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.splat = Path(self.tmp.name) / "scene.splat"
        self.splat.write_bytes(b"x" * 64)

    def tearDown(self):
        self.tmp.cleanup()

    def test_georeferenced_metadata_keeps_reference_and_lon_lat_point(self):
        stats = {
            "normalized_ordered_rmse": 0.02,
            "output_reference": {
                "type": "local_ENU",
                "origin_lat_lon_height": [48.5, -0.25, 12.0],
                "origin_projected": {"epsg": 2154},
            },
        }
        metadata = splat_metadata.build_metadata(self.splat, "images_to_3dgs", stats)
        self.assertEqual(metadata["output_reference"], stats["output_reference"])
        self.assertTrue(metadata["georeferenced"])
        self.assertEqual(metadata["crs"], "EPSG:2154")
        self.assertEqual(metadata["features"][0]["geometry"]["coordinates"], [-0.25, 48.5, 12.0])

    def test_splat_extent_is_percentile_box_of_centers_in_splat_frame(self):
        import numpy as np
        records = np.zeros((200, 8), dtype=np.float32)
        records[:, 0] = np.arange(200)
        records[:, 1] = -np.arange(200)
        records[:, 2] = 5.0
        self.splat.write_bytes(records.tobytes())
        extent = splat_metadata.splat_extent(self.splat)
        self.assertEqual(extent["method"], "percentile_1_99")
        np.testing.assert_allclose(extent["min"], [1.99, -197.01, 5.0], atol=1e-3)
        np.testing.assert_allclose(extent["max"], [197.01, -1.99, 5.0], atol=1e-3)

    def test_extent_only_written_for_georeferenced_splat(self):
        import numpy as np
        self.splat.write_bytes(np.ones((10, 8), dtype=np.float32).tobytes())
        extent = {"method": "percentile_1_99", "min": [0, 0, 0], "max": [1, 1, 1]}
        georef = splat_metadata.build_metadata(self.splat, "images_to_3dgs", {
            "output_reference": {"type": "local_ENU", "origin_lat_lon_height": [48.5, -0.25, 12.0],
                                 "origin_projected": {"epsg": 2154}}}, extent)
        self.assertEqual(georef["extent"], extent)
        plain = splat_metadata.build_metadata(self.splat, "images_to_3dgs", {}, extent)
        self.assertNotIn("extent", plain)

    def test_metadata_without_reference_has_no_output_reference(self):
        metadata = splat_metadata.build_metadata(self.splat, "panoramax_to_3dgs", {})
        self.assertNotIn("output_reference", metadata)
        self.assertFalse(metadata["georeferenced"])
        self.assertIsNone(metadata["features"][0]["geometry"])

    def test_spirula_gauge_provides_reference_when_no_georef_stats(self):
        gauge = Path(self.tmp.name) / "gauge.txt"
        gauge.write_text("# repère\noriented 1\nmetric 1\norigin_lat 48.5\norigin_lon -0.25\norigin_alt 12\n",
                         encoding="utf-8")
        stats = splat_metadata.load_reference(Path(self.tmp.name) / "georef_stats.json", 2154)
        metadata = splat_metadata.build_metadata(self.splat, "panoramax_to_3dgs", stats)
        self.assertTrue(metadata["georeferenced"])
        self.assertEqual(metadata["output_reference"]["origin_lat_lon_height"], [48.5, -0.25, 12.0])
        self.assertEqual(metadata["crs"], "EPSG:2154")
        self.assertEqual(metadata["features"][0]["geometry"]["coordinates"], [-0.25, 48.5, 12.0])

    def test_main_writes_next_to_splat(self):
        output = self.splat.with_name("scene.metadata.json")
        import sys
        argv = sys.argv
        sys.argv = ["splat_metadata.py", "--splat", str(self.splat), "--pipeline", "test"]
        try:
            with patch.dict(os.environ, GEOREF_CRS="EPSG:2154"):
                splat_metadata.main()
        finally:
            sys.argv = argv
        self.assertEqual(json.loads(output.read_text())["pipeline"], "test")


if __name__ == "__main__":
    unittest.main()
