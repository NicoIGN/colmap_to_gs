import unittest

import numpy as np

from tools.sfm.experimental import enrich_ground as tool


class OvershootingSurface(tool.GroundSurface):
    """Surface qui dépasse l'intervalle Z des échantillons pour une partie des points."""

    def height(self, xy):
        z = super().height(xy)
        overshoot = xy[:, 0] > np.median(xy[:, 0])
        return np.where(overshoot, self.zmax + 1.0, z)


class SyntheticPointsTest(unittest.TestCase):
    def test_points_outside_sample_z_range_are_dropped_not_fatal(self):
        grid = np.array([[x, y, 10.0 + 0.1 * (x + y)] for x in range(0, 40, 4) for y in range(0, 40, 4)], float)
        surface = OvershootingSurface(grid)
        xyz = np.column_stack([grid[:, :2], grid[:, 2] + 1.0])
        points, _ = tool.synthetic_points(xyz, surface, 0.5, np.random.default_rng(0))
        self.assertGreater(len(points), 0)
        self.assertTrue(np.all(points[:, 2] >= surface.zmin))
        self.assertTrue(np.all(points[:, 2] <= surface.zmax))


if __name__ == "__main__":
    unittest.main()
