import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from pyproj import Transformer

from tools.export import export_3dtiles as tool
from tools.export.filter_splats import SPLAT_DTYPE
from tools.export.filter_splat_by_bbox import enu_to_projected_function


EAST, NORTH = Transformer.from_crs(2154, 4326, always_xy=True).transform(651050, 6861050)
REFERENCE = {
    "type": "local_ENU",
    "units": "meters",
    "axes": ["East", "North", "Up"],
    "origin_lat_lon_height": [NORTH, EAST, 0.0],
    "origin_projected": {"epsg": 2154},
}
TILE_BOXES = {
    "tile_000_000": (651000, 6861000, 651110, 6861100),
    "tile_001_000": (651090, 6861000, 651200, 6861100),
}


class ExportTilesOverlapTest(unittest.TestCase):
    def test_owned_bounds_split_each_overlap_at_its_midline(self):
        bounds = tool.owned_bounds([TILE_BOXES["tile_000_000"], TILE_BOXES["tile_001_000"]])
        self.assertEqual(bounds[0], (-np.inf, -np.inf, 651100.0, np.inf))
        self.assertEqual(bounds[1], (651100.0, -np.inf, np.inf, np.inf))
        self.assertEqual(tool.owned_bounds([None, None]), [None, None])
        with self.assertRaises(ValueError):
            tool.owned_bounds([TILE_BOXES["tile_000_000"], None])

    def test_overlapping_tiles_write_each_splat_once(self):
        rng = np.random.default_rng(1)
        count = 4000
        splats = np.zeros(count, dtype=SPLAT_DTYPE)
        splats["position"] = np.column_stack([
            rng.uniform(-60, 160, count), rng.uniform(-20, 110, count), rng.uniform(0, 5, count)])
        splats["scale"] = 0.5
        splats["rgba"] = 200
        splats["rotation"] = [255, 128, 128, 128]
        centers = enu_to_projected_function(REFERENCE, 2154)(splats["position"].astype(np.float64))

        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            for name, (x0, y0, x1, y1) in TILE_BOXES.items():
                inside = (centers[:, 0] >= x0) & (centers[:, 0] < x1) & (centers[:, 1] >= y0) & (centers[:, 1] < y1)
                splat = folder / f"scene_{name}.splat"
                splats[inside].tofile(splat)
                splat.with_name(f"scene_{name}.metadata.json").write_text(json.dumps({
                    "output_reference": REFERENCE, "filter": {"bbox": [x0, y0, x1, y1]}}))

            tiles, origin = tool.load_tiles(folder)
            written = tool.write_ply_body(tiles, folder / "body.bin")

        union = ((centers[:, 0] >= 651000) & (centers[:, 0] < 651200)
                 & (centers[:, 1] >= 6861000) & (centers[:, 1] < 6861100))
        self.assertEqual(written, int(union.sum()))
        self.assertEqual(origin, (NORTH, EAST, 0.0))


if __name__ == "__main__":
    unittest.main()
