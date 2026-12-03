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
    def test_images_dir_exports_only_positions_with_an_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = root / "images" / "sub"
            images.mkdir(parents=True)
            (images / "a.jpg").write_bytes(b"x")
            source = root / "positions.txt"
            source.write_text("# origin_lat 48.878568493\n# origin_lon 2.340006728\n# origin_alt 48.907\n"
                              "a.jpg 0 0 0\nb.jpg 10 10 0\n", encoding="utf-8")
            target = root / "positions.geojson"
            result = subprocess.run([sys.executable, str(SCRIPT), str(source), "--images-dir", str(root / "images"),
                                     "-o", str(target)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            names = [ft["properties"]["image"] for ft in json.loads(target.read_text(encoding="utf-8"))["features"]]
            self.assertEqual(names, ["a.jpg"])

    def test_crs_header_without_origin_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "positions.txt"
            source.write_text("# crs EPSG:2154\na.jpg 100 50 0\n", encoding="utf-8")
            result = subprocess.run([sys.executable, str(SCRIPT), str(source), "-o", str(root / "out.geojson")],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("origin_lat", result.stderr)

    def test_epsg_input_crs_header_is_converted_to_enu(self):
        from pyproj import Transformer
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lat0, lon0, h0 = 48.878568493, 2.340006728, 48.907
            to_lambert = Transformer.from_crs("EPSG:4326", "EPSG:2154", always_xy=True)
            x0, y0 = to_lambert.transform(lon0, lat0)
            source = root / "positions.txt"
            source.write_text(f"# origin_lat {lat0}\n# origin_lon {lon0}\n# origin_alt {h0}\n# crs EPSG:2154\n"
                              f"a.jpg {x0 + 100:.4f} {y0 + 50:.4f} {h0}\n", encoding="utf-8")
            target = root / "positions.geojson"
            result = subprocess.run([sys.executable, str(SCRIPT), str(source), "--crs", "ENU", "-o", str(target)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            east, north, _ = json.loads(target.read_text(encoding="utf-8"))["features"][0]["geometry"]["coordinates"]
            # Grille Lambert (échelle ≈ 0,9996) : sans prise en compte du CRS, E serait voisin de 650 000 m.
            self.assertAlmostEqual(east, 100.0, delta=1.0)
            self.assertAlmostEqual(north, 50.0, delta=1.0)


if __name__ == "__main__":
    unittest.main()
