from pathlib import Path
import struct
import tempfile
import unittest

from tools.training.splat_budget import splat_budget


class SplatBudgetTest(unittest.TestCase):
    def test_budget_uses_registered_images_and_both_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            sparse = Path(directory)
            (sparse / "images.bin").write_bytes(struct.pack("<Q", 3))
            self.assertEqual(splat_budget(sparse, 1000, 200), (3, 600))
            self.assertEqual(splat_budget(sparse, 500, 200), (3, 500))
            self.assertEqual(splat_budget(sparse, 1000, 10**30), (3, 1000))

    def test_text_model_counts_image_headers_not_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            sparse = Path(directory)
            (sparse / "images.txt").write_text(
                "# images\n1 1 0 0 0 0 0 0 1 one.jpg\n\n"
                "2 1 0 0 0 0 0 0 1 two.jpg\n1 2 -1\n"
            )
            self.assertEqual(splat_budget(sparse, 1000, 200), (2, 400))

    def test_empty_and_truncated_models_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            sparse = Path(directory)
            (sparse / "images.bin").write_bytes(struct.pack("<Q", 0))
            with self.assertRaisesRegex(ValueError, "Aucune image"):
                splat_budget(sparse, 1000, 200)
            (sparse / "images.bin").write_bytes(b"bad")
            with self.assertRaisesRegex(ValueError, "illisible"):
                splat_budget(sparse, 1000, 200)


if __name__ == "__main__":
    unittest.main()
