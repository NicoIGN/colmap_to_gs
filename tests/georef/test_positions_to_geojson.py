import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[2] / "tools/georef/positions_to_geojson.py"


class PositionsToGeojsonTest(unittest.TestCase):
    def test_metric_positions_preserve_image_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "positions.txt"
            target = root / "positions.geojson"
            source.write_text(
                "# origin_lat 48.878568493\n# origin_lon 2.340006728\n"
                "# origin_alt 48.907\n"
                "stream_00000-000000_00001_0000001.jpg 821.3229 181.9728 5.3316\n",
                encoding="utf-8",
            )
            subprocess.run([sys.executable, str(SCRIPT), str(source), "-o", str(target)], check=True)
            feature = json.loads(target.read_text(encoding="utf-8"))["features"][0]
            self.assertEqual(feature["properties"]["image"], "stream_00000-000000_00001_0000001.jpg")
            self.assertEqual(feature["properties"]["index"], feature["properties"]["image"])
            self.assertEqual(feature["properties"]["extra"], [821.3229, 181.9728, 5.3316])

    def test_enu_output_is_relative_to_given_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "positions.txt"
            target = root / "positions.geojson"
            source.write_text("1 48.878568493 2.340006728 48.907\n", encoding="utf-8")
            result = subprocess.run([sys.executable, str(SCRIPT), str(source), "--crs", "ENU",
                                     "--enu-origin", "48.878568493,2.340006728,48.907", "-o", str(target)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            geojson = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(geojson["crs"]["properties"]["name"], "local_ENU")
            self.assertEqual(geojson["features"][0]["geometry"]["coordinates"], [0.0, 0.0, 0.0])

    def test_gauge_origin_exports_in_colmap_enu_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gauge = root / "gauge.txt"
            gauge.write_text("# frame\noriented 1\nmetric 1\norigin_lat 48.878568493\n"
                             "origin_lon 2.340006728\norigin_alt 48.907\n", encoding="utf-8")
            source = root / "positions.txt"
            source.write_text("1 48.879568493 2.340006728 48.907\n", encoding="utf-8")
            target = root / "positions.geojson"
            result = subprocess.run([sys.executable, str(SCRIPT), str(source), "--gauge", str(gauge), "-o", str(target)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            geometry = json.loads(target.read_text(encoding="utf-8"))["features"][0]["geometry"]
            self.assertAlmostEqual(geometry["coordinates"][0], 0.0, places=6)
            self.assertAlmostEqual(geometry["coordinates"][1], 111.2, delta=0.1)

    def test_numeric_index_does_not_invent_image_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "positions.txt"
            target = root / "positions.geojson"
            source.write_text("1 48.87 2.34 50\n", encoding="utf-8")
            subprocess.run([sys.executable, str(SCRIPT), str(source), "-o", str(target)], check=True)
            properties = json.loads(target.read_text(encoding="utf-8"))["features"][0]["properties"]
            self.assertEqual(properties["index"], 1)
            self.assertNotIn("image", properties)


if __name__ == "__main__":
    unittest.main()
