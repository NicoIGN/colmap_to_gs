from pathlib import Path
import tempfile
import unittest

from tools.training.sparse_roi import sparse_roi


class SparseRoiTest(unittest.TestCase):
    def test_box_spans_points_and_dilates_half_extents_from_centre(self):
        with tempfile.TemporaryDirectory() as directory:
            sparse = Path(directory)
            (sparse / "points3D.txt").write_text(
                "# points\n"
                "1 0 0 0 255 255 255 0.1 1 0\n"
                "2 4 -2 6 0 0 0 0.1 1 0\n"
            )
            region = sparse_roi(sparse, 0.05)
            self.assertEqual(region["type"], "box")
            self.assertEqual(region["center"], [2.0, -1.0, 3.0])
            self.assertAlmostEqual(region["half"][0], 2.1)
            self.assertAlmostEqual(region["half"][1], 1.05)
            self.assertAlmostEqual(region["half"][2], 3.15)

    def test_empty_model_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            sparse = Path(directory)
            (sparse / "points3D.txt").write_text("# none\n")
            with self.assertRaises(ValueError):
                sparse_roi(sparse, 0.05)


if __name__ == "__main__":
    unittest.main()
