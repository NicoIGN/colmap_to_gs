import json
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/georef"))
import gps_positions_file  # noqa: E402


class StacPositionsTest(unittest.TestCase):
    def test_stac_point_primes_and_missing_metadata_gives_none(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            images = root / "selected"
            (images / "640x480").mkdir(parents=True)
            (root / "dataset/metadata").mkdir(parents=True)
            for name in ("a", "b"):
                Image.new("RGB", (4, 4)).save(images / "640x480" / f"{name}.jpg")
            (root / "dataset/metadata/a.json").write_text(json.dumps(
                {"feature": {"geometry": {"type": "Point", "coordinates": [2.35, 48.88, 54.3]}}}))
            result = gps_positions_file.from_images(images, root / "dataset")
            self.assertEqual(result["640x480/a.jpg"], (48.88, 2.35, 54.3))
            self.assertIsNone(result["640x480/b.jpg"][0])


if __name__ == "__main__":
    unittest.main()
