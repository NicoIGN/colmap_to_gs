import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools" / "sfm" / "spirula"))

from make_metric_positions import build  # noqa: E402
from gps_to_metric_positions import read_metric_positions, to_local_enu  # noqa: E402


class MakeMetricPositionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.events = self.root / "events.txt"
        self.events.write_text("0001 100.0\n0002 101.0\n0003 102.0\n")
        self.pos = self.root / "traj.pos"
        self.pos.write_text(
            "100.0 48.8700 2.3500 50.0\n"
            "101.0 48.8701 2.3502 50.5\n"
            "102.0 48.8702 2.3504 51.0\n"
        )
        self.images = [Path(f"stream_00001-000000_0000{i}_000000{i}.jpg") for i in (1, 2, 3)]

    def tearDown(self):
        self.tmp.cleanup()

    def test_projected_and_geographic_outputs_match_local_enu(self):
        origin, geo, _ = build(self.images, self.events, self.pos, "EPSG:4326")
        _, projected, _ = build(self.images, self.events, self.pos, "EPSG:2154")
        _, local, _ = build(self.images, self.events, self.pos, "local_ENU")
        for name, lines in (("geo", geo), ("proj", projected)):
            path = self.root / f"{name}.txt"
            path.write_text("\n".join(
                [f"# origin_lat {origin[0]}", f"# origin_lon {origin[1]}", f"# origin_alt {origin[2]}",
                 f"# crs {'EPSG:4326' if name == 'geo' else 'EPSG:2154'}"] + lines) + "\n")
        _, crs_geo, raw_geo = read_metric_positions(self.root / "geo.txt")
        _, crs_proj, raw_proj = read_metric_positions(self.root / "proj.txt")
        expected = {line.split()[0]: tuple(float(v) for v in line.split()[1:]) for line in local}
        for name in expected:
            geo_enu = to_local_enu(raw_geo[name], crs_geo, origin)
            proj_enu = to_local_enu(raw_proj[name], crs_proj, origin)
            for got in (geo_enu, proj_enu):
                for a, b in zip(got, expected[name]):
                    self.assertLess(abs(a - b), 0.01)

    def test_image_without_event_is_skipped(self):
        extra = Path("stream_00001-000000_00009_0000009.jpg")
        _, lines, skipped = build(self.images + [extra], self.events, self.pos, "local_ENU")
        self.assertEqual(len(lines), 3)
        self.assertEqual(len(skipped), 1)


if __name__ == "__main__":
    unittest.main()
