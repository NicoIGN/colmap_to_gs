import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tools" / "sfm" / "spirula"))

import positions_to_xmp  # noqa: E402
from positions_to_geojson import enu_to_geodetic  # noqa: E402

ORIGIN = (48.878568493, 2.340006728, 48.907)


def parse_dms(text):
    value, hemi = text[:-1], text[-1]
    degrees, minutes = value.split(",")
    result = float(degrees) + float(minutes) / 60
    return -result if hemi in "SW" else result


class PositionsToXmpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.positions = root / "positions.txt"
        self.positions.write_text(
            f"# origin_lat {ORIGIN[0]}\n# origin_lon {ORIGIN[1]}\n# origin_alt {ORIGIN[2]}\n"
            "img_a.jpg 0 0 0\nimg_b.jpg 300 -500 -5\n",
            encoding="utf-8",
        )
        self.images = root / "images"
        (self.images / "sub").mkdir(parents=True)
        (self.images / "img_a.jpg").write_bytes(b"x")
        (self.images / "sub" / "img_b.jpg").write_bytes(b"x")
        (self.images / "img_c.jpg").write_bytes(b"x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_sidecars_round_trip_to_the_positions_frame(self):
        written, missing = positions_to_xmp.write_sidecars(self.positions, self.images)
        self.assertEqual((written, missing), (2, 1))
        self.assertFalse((self.images / "img_c.jpg.xmp").exists())
        text = (self.images / "sub" / "img_b.jpg.xmp").read_text(encoding="utf-8")
        lat = parse_dms(text.split('exif:GPSLatitude="')[1].split('"')[0])
        lon = parse_dms(text.split('exif:GPSLongitude="')[1].split('"')[0])
        alt_ref = text.split('exif:GPSAltitudeRef="')[1].split('"')[0]
        alt_value, alt_den = text.split('exif:GPSAltitude="')[1].split('"')[0].split("/")
        alt = float(alt_value) / float(alt_den) * (-1 if alt_ref == "1" else 1)
        expected = enu_to_geodetic(300, -500, -5, ORIGIN)
        self.assertAlmostEqual(lat, expected[0], places=7)
        self.assertAlmostEqual(lon, expected[1], places=7)
        self.assertAlmostEqual(alt, expected[2], places=2)

    def test_unknown_origin_is_refused(self):
        self.positions.write_text("img_a.jpg 0 0 0\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            positions_to_xmp.write_sidecars(self.positions, self.images)


if __name__ == "__main__":
    unittest.main()
