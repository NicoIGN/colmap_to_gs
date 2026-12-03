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


class NearCameraTest(unittest.TestCase):
    def test_distance_is_planimetric_and_strictly_bounded_by_radius(self):
        centers = np.array([[0.0, 0.0, 100.0]])
        points = np.array([[3.0, 0.0, 0.0], [0.0, 4.5, 0.0], [5.0, 0.0, 0.0]])
        np.testing.assert_array_equal(tool.near_camera_mask(points, centers, 4.0), [True, False, False])

    def test_no_camera_keeps_nothing(self):
        mask = tool.near_camera_mask(np.zeros((2, 3)), np.empty((0, 3)), 4.0)
        np.testing.assert_array_equal(mask, [False, False])


class PolynomialSurfaceTest(unittest.TestCase):
    def test_quadratic_ground_is_recovered_from_samples(self):
        x, y = np.meshgrid(np.arange(0, 60, 5.0), np.arange(0, 60, 5.0))
        xy = np.column_stack([x.ravel(), y.ravel()])
        z = 0.01 * xy[:, 0] ** 2 - 0.02 * xy[:, 0] * xy[:, 1] + 0.5 * xy[:, 1]
        surface = tool.PolynomialGroundSurface(np.column_stack([xy, z]))
        probe = np.array([[17.3, 22.1], [40.0, 35.5]])
        expected = 0.01 * probe[:, 0] ** 2 - 0.02 * probe[:, 0] * probe[:, 1] + 0.5 * probe[:, 1]
        np.testing.assert_allclose(surface.height(probe), expected, atol=1e-6)

    def test_overshoot_beyond_tolerance_is_dropped_within_tolerance_kept(self):
        grid = np.array([[x, y, 10.0] for x in range(0, 40, 4) for y in range(0, 40, 4)], float)
        xyz = np.column_stack([grid[:, :2], grid[:, 2] + 1.0])
        for offset, kept in ((0.01, True), (0.5, False)):
            class Offset(tool.PolynomialGroundSurface):
                def height(self, xy, offset=offset):
                    return np.full(len(xy), self.zmax + offset)
            surface = Offset(grid)
            points, _ = tool.synthetic_points(xyz, surface, 0.5, np.random.default_rng(0))
            self.assertEqual(len(points) > 0, kept)


if __name__ == "__main__":
    unittest.main()
