import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/libs/python"))
from crs import epsg_code, normalize_crs  # noqa: E402


class NormalizeCrsTest(unittest.TestCase):
    def test_accepts_bare_and_case_insensitive_codes(self):
        for value in ("2154", "epsg:2154", "EPSG:2154", " Epsg:2154 "):
            self.assertEqual(normalize_crs(value), "EPSG:2154")
        self.assertEqual(epsg_code("epsg:2154"), 2154)

    def test_rejects_non_epsg_codes(self):
        for value in ("", "EPSG:", "EPSG:0", "2154.5", "lambert93", "EPSG:2154:1"):
            with self.assertRaises(ValueError):
                normalize_crs(value)


if __name__ == "__main__":
    unittest.main()
