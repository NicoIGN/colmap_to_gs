import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

import numpy as np

for _module in ("fiona", "pyproj"):
    try:
        __import__(_module)
    except ImportError as error:
        raise RuntimeError(
            f"Module '{_module}' absent : pip install fiona pyproj") from error


SOURCE = Path(__file__).resolve().parents[2] / "tools/georef"
SPEC = importlib.util.spec_from_file_location(
    "gpx_georeference", SOURCE / "georef_colmap_from_gpx.py")
gpx_tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gpx_tool)


class RealGpxGeoreferenceTest(unittest.TestCase):
    def test_gpx_positions_feed_common_positions_alignment(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            track = root / "source.gpx"
            t = np.linspace(0, 1, 30)
            lat = 48.87 + 0.002 * t + 0.0004 * np.sin(t * 7)
            lon = 2.34 + 0.003 * t + 0.0005 * np.sin(t * 11)
            height = 50 + 10 * np.sin(t * 5)
            track.write_text(
                '<gpx><trk><trkseg>' +
                "".join(f'<trkpt lat="{a}" lon="{b}"><ele>{h}</ele></trkpt>'
                        for a, b, h in zip(lat, lon, height)) +
                '</trkseg></trk></gpx>')
            expected = gpx_tool.read_gpx(track)["segments"][0]
            angle = 0.7
            rotation = np.array([[np.cos(angle), -np.sin(angle), 0],
                                 [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
            centers = (expected - [100, 200, 30]) @ rotation / 2.5
            sparse = root / "sfm/sparse/0"
            sparse.mkdir(parents=True)
            # One PINHOLE camera; images have identity world-to-camera rotation.
            (sparse / "cameras.bin").write_bytes(
                struct.pack("<QiiQQdddd", 1, 1, 1, 640, 480, 500, 500, 320, 240))
            with (sparse / "images.bin").open("wb") as stream:
                stream.write(struct.pack("<Q", len(centers)))
                for index, center in enumerate(centers):
                    stream.write(struct.pack("<i7di", index + 1, 1, 0, 0, 0,
                                             *(-center), 1))
                    stream.write(f"h00/paris_f{index:06d}.jpg".encode() + b"\0")
                    stream.write(struct.pack("<Q", 0))
            point = centers[10] + [1, 2, 3]
            (sparse / "points3D.bin").write_bytes(
                struct.pack("<Q", 1) +
                struct.pack("<QdddBBBdQ", 1, *point, 255, 0, 0, 0.1, 0))
            positions = root / "georef/gpx_positions.txt"
            result = subprocess.run(
                [sys.executable, str(SOURCE / "gpx_to_positions.py"), "--gpx", str(track),
                 "--sparse", str(sparse), "--output", str(positions), "--view-prefix", "h00",
                 "--allow-uncertain"],
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            gps_tool = importlib.util.spec_from_file_location("georef_gps", SOURCE / "georef_gps.py")
            georef_gps = importlib.util.module_from_spec(gps_tool)
            gps_tool.loader.exec_module(georef_gps)
            located = georef_gps.read_positions(positions)
            self.assertEqual(len(located), len(centers))
            origin = georef_gps.read_header_origin(positions)
            enu = np.array([located[f"h00/paris_f{i:06d}.jpg"] for i in range(len(centers))])
            track_enu = gpx_tool.enu_to_wgs84(expected, gpx_tool.read_gpx(track)["origin"])
            local = (gpx_tool.geodetic_to_ecef(track_enu[:, 1], track_enu[:, 0], track_enu[:, 2]) -
                     gpx_tool.geodetic_to_ecef(*origin)) @ gpx_tool.enu_rotation(origin).T
            # Chaque image reçoit le point de la trace GPX le plus proche de son centre recalé.
            self.assertLess(float(np.sqrt(np.mean(np.sum((enu - local) ** 2, axis=1)))), 2)

            aligned = root / "georef/0"
            result = subprocess.run(
                [sys.executable, str(SOURCE / "georef_gps.py"), "--sparse", str(sparse),
                 "--output", str(aligned), "--positions", str(positions), "--crs", "EPSG:2154",
                 "--mode", "align", "--max-error", "20", "--sparse-origin", "positions"],
                capture_output=True, text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            stats = json.loads((aligned / "georef_stats.json").read_text())
            self.assertEqual(stats["status"], "georeferenced")
            self.assertEqual(stats["output_reference"]["units"], "meters")
            self.assertEqual((sparse / "points3D.bin").read_bytes()[16:40],
                             struct.pack("<ddd", *point))
            sidecar = root / "scene.georef.json"
            sidecar.write_text(json.dumps(stats))
            converter_spec = importlib.util.spec_from_file_location(
                "splat_convert", SOURCE.parent / "export/export_3dtiles.py")
            converter = importlib.util.module_from_spec(converter_spec)
            converter_spec.loader.exec_module(converter)
            self.assertIsNotNone(converter.read_georeference(sidecar))

if __name__ == "__main__":
    unittest.main()
