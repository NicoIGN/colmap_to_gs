import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PIL import Image
from pyproj import Transformer

from tools.grid.grid_tiles import (
    parse_bbox,
    plan_tiles,
    positions_geojson,
    read_positions,
    select_from_metric,
    select_images,
    tiles_geojson,
    keep_tiles_with_core_images,
    link_selection,
    protect_existing_grid,
    write_manifest,
    write_tile_metric,
)


class PlanTilesTest(unittest.TestCase):
    def test_tiles_cover_bbox_with_overlap_and_last_tile_aligned(self):
        tiles = plan_tiles((0, 0, 10, 4), tile_size=4, overlap=1, margin=2)
        cores_x = sorted({(t["core"][0], t["core"][2]) for t in tiles})
        self.assertEqual(cores_x, [(0, 5), (3, 9), (7, 10)])
        self.assertEqual({(t["core"][1], t["core"][3]) for t in tiles}, {(0, 4)})
        self.assertEqual(len(tiles), 3)

    def test_overlap_does_not_create_marginal_tiles(self):
        tiles = plan_tiles((651500, 6864000, 651700, 6864200),
                           tile_size=100, overlap=1, margin=10)
        self.assertEqual(len(tiles), 4)
        self.assertEqual([tile["core"] for tile in tiles], [
            [651500, 6864000, 651601, 6864101],
            [651599, 6864000, 651700, 6864101],
            [651500, 6864099, 651601, 6864200],
            [651599, 6864099, 651700, 6864200],
        ])
        self.assertEqual(tiles[0]["compute"], [651490, 6863990, 651611, 6864111])

    def test_single_tile_is_not_extended_beyond_bbox(self):
        tiles = plan_tiles((0, 0, 2, 3), tile_size=4, overlap=1, margin=0)
        self.assertEqual(len(tiles), 1)
        self.assertEqual(tiles[0]["core"], [0, 0, 2, 3])

    def test_existing_grid_with_same_geometry_can_be_resumed(self):
        tiles = plan_tiles((0, 0, 8, 4), tile_size=4, overlap=1, margin=2)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "work/tile_000_000").mkdir(parents=True)
            manifest = root / "manifest.json"
            write_manifest(manifest, (0, 0, 8, 4), 2154, 4, 1, 2, tiles)
            protect_existing_grid(manifest, 2154, tiles)
            with self.assertRaisesRegex(ValueError, "Grille existante incompatible"):
                protect_existing_grid(manifest, 2154, plan_tiles((0, 0, 8, 4), 4, 0, 2))

    def test_tiles_geojson_is_wgs84_polygon_per_core_tile(self):
        tiles = plan_tiles((650000, 6860000, 650008, 6860004), tile_size=4, overlap=0, margin=2)
        collection = tiles_geojson(tiles, 2154)
        self.assertEqual(collection["type"], "FeatureCollection")
        self.assertEqual(collection["crs"], {
            "type": "name", "properties": {"name": "urn:ogc:def:crs:EPSG::4326"},
        })
        self.assertEqual(len(collection["features"]), len(tiles))
        feature = collection["features"][0]
        self.assertEqual(feature["properties"]["id"], "tile_000_000")
        ring = feature["geometry"]["coordinates"][0]
        self.assertEqual(ring[0], ring[-1])
        lons = [p[0] for p in ring]
        lats = [p[1] for p in ring]
        self.assertTrue(-5 < min(lons) < max(lons) < 10)
        self.assertTrue(40 < min(lats) < max(lats) < 60)
        expected = Transformer.from_crs(2154, 4326, always_xy=True).transform(*tiles[0]["core"][:2])
        self.assertAlmostEqual(ring[0][0], expected[0])
        self.assertAlmostEqual(ring[0][1], expected[1])

    def test_tiles_geojson_can_stay_in_native_crs(self):
        tiles = plan_tiles((650000, 6860000, 650008, 6860004), tile_size=4, overlap=0, margin=2)
        collection = tiles_geojson(tiles, 2154, out_epsg=2154)
        self.assertEqual(collection["crs"]["properties"]["name"], "urn:ogc:def:crs:EPSG::2154")
        ring = collection["features"][0]["geometry"]["coordinates"][0]
        self.assertEqual(ring[0], [650000.0, 6860000.0])
        xs = [p[0] for p in ring]
        self.assertEqual((min(xs), max(xs)), (650000.0, 650004.0))

    def test_positions_geojson_is_in_out_crs_with_tile_membership(self):
        tiles = plan_tiles((650000, 6860000, 650008, 6860004), tile_size=4, overlap=0, margin=2)
        points = {"inside.jpg": (650002.0, 6860002.0), "outside.jpg": (650100.0, 6860100.0)}
        collection = positions_geojson(points, tiles, 2154, out_epsg=2154)
        self.assertEqual(collection["crs"]["properties"]["name"], "urn:ogc:def:crs:EPSG::2154")
        by_name = {f["properties"]["name"]: f for f in collection["features"]}
        self.assertEqual(by_name["inside.jpg"]["geometry"]["coordinates"], [650002.0, 6860002.0])
        self.assertTrue(by_name["inside.jpg"]["properties"]["tiles"])
        self.assertEqual(by_name["outside.jpg"]["properties"]["tiles"], [])

    def test_image_count_is_exported_to_geojson_properties(self):
        tiles = plan_tiles((650000, 6860000, 650008, 6860004), tile_size=4, overlap=0, margin=2)
        tiles[0]["image_count"] = 7
        collection = tiles_geojson(tiles, 2154, out_epsg=2154)
        self.assertEqual(collection["features"][0]["properties"]["image_count"], 7)
        self.assertNotIn("image_count", collection["features"][1]["properties"])

    def test_compute_box_is_core_enlarged_by_margin(self):
        first = plan_tiles((0, 0, 10, 4), tile_size=4, overlap=1, margin=2)[0]
        self.assertEqual(first["core"], [0, 0, 5, 4])
        self.assertEqual(first["compute"], [-2, -2, 7, 6])

    def test_overlap_must_be_smaller_than_tile(self):
        with self.assertRaises(ValueError):
            plan_tiles((0, 0, 10, 10), tile_size=4, overlap=4, margin=0)

    def test_bbox_must_be_ordered(self):
        with self.assertRaises(ValueError):
            parse_bbox("10,0,0,4")


class SelectImagesTest(unittest.TestCase):
    TILES = plan_tiles((651000, 6861000, 653000, 6863000), tile_size=2000, overlap=0, margin=0)

    def _lat_lon_centre(self):
        to_wgs84 = Transformer.from_crs("EPSG:2154", "EPSG:4326", always_xy=True)
        lon, lat = to_wgs84.transform(652000, 6862000)
        return lat, lon

    def test_image_without_gps_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            Image.new("RGB", (8, 8)).save(Path(folder) / "no_gps.jpg")
            with self.assertRaisesRegex(ValueError, "no_gps.jpg.*aucune position"):
                select_images(folder, 2154, self.TILES)

    def test_external_positions_replace_missing_exif(self):
        lat, lon = self._lat_lon_centre()
        with tempfile.TemporaryDirectory() as folder:
            Image.new("RGB", (8, 8)).save(Path(folder) / "pano_1.jpg")
            selection = select_images(folder, 2154, self.TILES, {"pano_1.jpg": (lat, lon, 0.0)})
            self.assertEqual([p.name for paths in selection.values() for p in paths], ["pano_1.jpg"])

    def test_metric_positions_count_without_images_dir(self):
        from tools.sfm.spirula.gps_to_metric_positions import to_enu
        lat, lon = self._lat_lon_centre()
        origin = (lat + 0.01, lon - 0.01, 0.0)
        east, north, up = to_enu(lat, lon, 0.0, origin)
        with tempfile.TemporaryDirectory() as folder:
            metric = Path(folder) / "metric.txt"
            metric.write_text(f"# origin_lat {origin[0]}\n# origin_lon {origin[1]}\n# origin_alt 0\n"
                              f"pano_1.jpg {east} {north} {up}\npano_far.jpg 1e6 1e6 0\n", encoding="utf-8")
            selection = select_from_metric(None, 2154, self.TILES, metric)
            self.assertEqual([p.name for paths in selection.values() for p in paths], ["pano_1.jpg"])

    def test_metric_positions_select_without_reading_exif(self):
        from tools.sfm.spirula.gps_to_metric_positions import to_enu
        lat, lon = self._lat_lon_centre()
        origin = (lat + 0.01, lon - 0.01, 0.0)
        east, north, up = to_enu(lat, lon, 0.0, origin)
        with tempfile.TemporaryDirectory() as folder:
            Image.new("RGB", (8, 8)).save(Path(folder) / "pano_1.jpg")
            metric = Path(folder) / "metric.txt"
            metric.write_text(f"# origin_lat {origin[0]}\n# origin_lon {origin[1]}\n# origin_alt 0\n"
                              f"pano_1.jpg {east} {north} {up}\n", encoding="utf-8")
            selection = select_from_metric(folder, 2154, self.TILES, metric)
        self.assertEqual([p.name for paths in selection.values() for p in paths], ["pano_1.jpg"])

    def test_positions_file_format_is_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            positions = Path(folder) / "positions.txt"
            positions.write_text("# commentaire\npano_1.jpg 48.85\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "ligne 2"):
                read_positions(positions)


class CoreImageSelectionTest(unittest.TestCase):
    def test_tile_with_images_only_in_margin_is_not_computed(self):
        tiles = [
            {"id": "tile_000_000", "core": [0, 0, 100, 100], "compute": [-50, -50, 150, 150]},
            {"id": "tile_000_001", "core": [100, 0, 200, 100], "compute": [50, -50, 250, 150]},
        ]
        margin_only, core = Path("margin.jpg"), Path("core.jpg")
        selection = {"tile_000_000": [margin_only], "tile_000_001": [core]}
        points = {"margin.jpg": (120.0, 50.0), "core.jpg": (150.0, 50.0)}
        kept = keep_tiles_with_core_images(selection, points, tiles)
        self.assertEqual(kept["tile_000_000"], [])
        self.assertEqual(kept["tile_000_001"], [core])


class StaleSelectionTest(unittest.TestCase):
    def test_links_from_a_previous_selection_are_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "src"
            source.mkdir()
            kept, margin = source / "kept.jpg", source / "margin.jpg"
            kept.write_bytes(b"k")
            margin.write_bytes(b"m")
            output = root / "out"
            link_selection({"tile_000_000": [kept, margin]}, output)
            link_selection({"tile_000_000": [kept]}, output)
            self.assertEqual(sorted(p.name for p in (output / "tile_000_000" / "images").iterdir()), ["kept.jpg"])

    def test_metric_file_is_removed_when_tile_has_no_image(self):
        tile = {"id": "tile_000_000", "core": [0, 0, 100, 100], "compute": [-50, -50, 150, 150]}
        with tempfile.TemporaryDirectory() as folder:
            stale = Path(folder) / "tile_000_000" / "metric_positions.txt"
            stale.parent.mkdir(parents=True)
            stale.write_text("stale\n")
            global_metric = Path(folder) / "global.txt"
            global_metric.write_text("# origin_lat 48.0\n# origin_lon 2.0\n# origin_alt 0\nother.jpg 0 0 0\n")
            write_tile_metric({"tile_000_000": []}, [tile], 2154, folder, positions=None, global_metric=global_metric)
            self.assertFalse(stale.exists())


class TileMetricPositionsTest(unittest.TestCase):
    def test_each_tile_gets_its_own_metric_file_with_only_its_images(self):
        tiles = [
            {"id": "t0", "core": [0, 0, 500, 500], "compute": [-50, -50, 550, 550]},
            {"id": "t1", "core": [500, 0, 1000, 500], "compute": [450, -50, 1050, 550]},
        ]
        to_wgs84 = Transformer.from_crs("EPSG:2154", "EPSG:4326", always_xy=True)
        lon_a, lat_a = to_wgs84.transform(100, 100)
        lon_b, lat_b = to_wgs84.transform(900, 100)
        selection = {"t0": [Path("a.jpg")], "t1": [Path("b.jpg")]}
        with tempfile.TemporaryDirectory() as folder:
            positions = {"a.jpg": (lat_a, lon_a, 0.0), "b.jpg": (lat_b, lon_b, 0.0)}
            written = write_tile_metric(selection, tiles, 2154, folder, positions=positions)
            lines = written["t1"].read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines[0].startswith("# origin_lat"))
        self.assertEqual([line.split()[0] for line in lines if not line.startswith("#")], ["b.jpg"])


if __name__ == "__main__":
    unittest.main()
