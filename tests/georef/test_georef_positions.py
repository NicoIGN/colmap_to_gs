import contextlib
import io
import json
import math
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pycolmap

from tools.georef.georef_gps import read_positions, run_positions as run
from tools.sfm.spirula.gps_to_metric_positions import check_gauge

if not hasattr(pycolmap.Reconstruction, "add_camera_with_trivial_rig"):
    raise RuntimeError(
        f"pycolmap {getattr(pycolmap, '__version__', '?')} trop ancien pour ces tests : "
        "installer pycolmap==4.2.1 (wheels macOS 14+ arm64 ; Python >= 3.10)")


def write_sparse(folder, centers):
    camera = pycolmap.Camera(model="PINHOLE", width=16, height=16, params=[8, 8, 8, 8], camera_id=1)
    model = pycolmap.Reconstruction()
    model.add_camera_with_trivial_rig(camera)
    for index, center in enumerate(centers):
        image = pycolmap.Image(name=f"p{index}.jpg", camera_id=1, image_id=index + 1,
                               keypoints=np.array([[8., 8.]]))
        model.add_image_with_trivial_frame(image, pycolmap.Rigid3d(pycolmap.Rotation3d(np.eye(3)), -np.asarray(center)))
    folder.mkdir()
    model.write(str(folder))


class GeorefPositionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.local = np.array([[0, 0, 0], [10, 0, 1], [10, 8, 2], [0, 8, 0.5], [5, 4, 1.5]], float)
        self.target = 2 * self.local + [1000, 2000, 50]
        self.origin = (48.0, 2.0, 100.0)

    def tearDown(self):
        self.tmp.cleanup()

    def write_positions(self, target, path=None, origin=None):
        origin = origin or self.origin
        path = path or self.root / "positions.txt"
        lines = [f"# origin_lat {origin[0]}", f"# origin_lon {origin[1]}", f"# origin_alt {origin[2]}"]
        lines += [f"p{i}.jpg {x} {y} {z}" for i, (x, y, z) in enumerate(target)]
        path.write_text("\n".join(lines) + "\n")
        return path

    def test_same_basename_in_subfolders_matches_full_path(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        names = ["pano_a/face_0.jpg", "pano_b/face_0.jpg", "pano_c/face_0.jpg", "pano_d/face_0.jpg", "pano_e/face_0.jpg"]
        camera = pycolmap.Camera(model="PINHOLE", width=16, height=16, params=[8, 8, 8, 8], camera_id=1)
        model = pycolmap.Reconstruction()
        model.add_camera_with_trivial_rig(camera)
        for index, (name, center) in enumerate(zip(names, self.local)):
            image = pycolmap.Image(name=name, camera_id=1, image_id=index + 1, keypoints=np.array([[8., 8.]]))
            model.add_image_with_trivial_frame(image, pycolmap.Rigid3d(pycolmap.Rotation3d(np.eye(3)), -center))
        sparse.mkdir()
        model.write(str(sparse))
        path = self.root / "positions.txt"
        path.write_text("# origin_lat 48.0\n# origin_lon 2.0\n# origin_alt 100\n" +
                        "".join(f"{n} {x} {y} {z}\n" for n, (x, y, z) in zip(names, self.target)))
        with contextlib.redirect_stdout(io.StringIO()):
            run(sparse, output, path, 2154, 20.0, mode="align")
        aligned = pycolmap.Reconstruction(str(output))
        centers = {image.name: image.projection_center() for image in aligned.images.values()}
        for name, target in zip(names, self.target):
            np.testing.assert_allclose(centers[name], target, atol=1e-6)

    def test_epsg_header_positions_are_converted_to_local_enu(self):
        from pyproj import Geod, Transformer
        from tools.sfm.spirula.gps_to_metric_positions import read_metric_positions, to_local_enu
        lat0, lon0 = self.origin[0], self.origin[1]
        geod = Geod(ellps="GRS80")
        east_lon, east_lat, _ = geod.fwd(lon0, lat0, 90.0, 100.0)
        lon, lat, _ = geod.fwd(east_lon, east_lat, 0.0, 50.0)
        to_lambert = Transformer.from_crs("EPSG:4326", "EPSG:2154", always_xy=True)
        x, y = to_lambert.transform(lon, lat)
        path = self.root / "positions_epsg.txt"
        path.write_text(f"# origin_lat {lat0}\n# origin_lon {lon0}\n# origin_alt {self.origin[2]}\n"
                        f"# crs epsg:2154\np0.jpg {x} {y} {self.origin[2] + 3.0}\n")
        origin, crs, raw = read_metric_positions(path)
        self.assertEqual(crs, "EPSG:2154")
        east, north, up = to_local_enu(raw["p0.jpg"], crs, origin)
        self.assertLess(abs(east - 100.0), 0.05)
        self.assertLess(abs(north - 50.0), 0.05)
        self.assertAlmostEqual(up, 3.0, places=6)

    def test_geographic_header_positions_are_converted_to_local_enu(self):
        from pyproj import Geod
        from tools.sfm.spirula.gps_to_metric_positions import read_metric_positions, to_local_enu
        lat0, lon0 = self.origin[0], self.origin[1]
        geod = Geod(ellps="GRS80")
        east_lon, east_lat, _ = geod.fwd(lon0, lat0, 90.0, 100.0)
        lon, lat, _ = geod.fwd(east_lon, east_lat, 0.0, 50.0)
        path = self.root / "positions_wgs84.txt"
        path.write_text(f"# origin_lat {lat0}\n# origin_lon {lon0}\n# origin_alt {self.origin[2]}\n"
                        f"# crs EPSG:4326\np0.jpg {lon} {lat} {self.origin[2] + 3.0}\n")
        origin, crs, raw = read_metric_positions(path)
        self.assertEqual(crs, "EPSG:4326")
        east, north, up = to_local_enu(raw["p0.jpg"], crs, origin)
        self.assertLess(abs(east - 100.0), 0.01)
        self.assertLess(abs(north - 50.0), 0.01)
        self.assertAlmostEqual(up, 3.0, places=6)

    def test_sparse_is_aligned_on_positions_and_gauge_is_written(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        write_sparse(sparse, self.local)
        positions = self.write_positions(self.target)
        run(sparse, output, positions, 2154, 20.0, mode="align")
        aligned = pycolmap.Reconstruction(str(output))
        centers = np.array([aligned.images[i + 1].projection_center() for i in range(len(self.local))])
        np.testing.assert_allclose(centers, self.target, atol=1e-6)
        self.assertEqual(check_gauge(output / "gauge.txt", self.origin), [])
        self.assertFalse(json.loads((output / "georef_stats.json").read_text())["method_gap_alert"])

    def test_time_offset_between_gps_and_images_is_estimated_and_corrected(self):
        def path(frames):
            frames = np.asarray(frames, float)
            angle = (frames + 0.03 * frames ** 2) / 25
            return np.stack([40 * np.sin(angle), 40 * (1 - np.cos(angle)), 0.02 * frames], axis=1)

        frames = np.arange(40)
        sparse = self.root / "sparse"
        write_sparse(sparse, path(frames))
        positions = self.write_positions(path(frames - 1.5) + [1000, 2000, 50])
        report = {}
        for enabled in (False, True):
            output = self.root / f"georef_{enabled}"
            with contextlib.redirect_stdout(io.StringIO()):
                run(sparse, output, positions, 2154, 20.0, mode="align", time_offset=enabled)
            report[enabled] = json.loads((output / "georef_stats.json").read_text())
        self.assertEqual(report[False]["time_offset_frames"], 0.0)
        self.assertAlmostEqual(report[True]["time_offset_frames"], 1.5, delta=0.2)
        self.assertLess(report[True]["rmse_m"], 0.4 * report[False]["rmse_m"])

    def test_horizontal_only_error_keeps_images_with_bad_gps_altitude(self):
        angle = np.arange(30) / 5
        local = np.stack([30 * np.cos(angle), 30 * np.sin(angle), np.zeros(30)], axis=1)
        target = local + [1000, 2000, 50]
        target[:6, 2] += 4.0
        sparse = self.root / "sparse"
        write_sparse(sparse, local)
        positions = self.write_positions(target)
        report = {}
        for use_altitude in (True, False):
            output = self.root / f"georef_{use_altitude}"
            with contextlib.redirect_stdout(io.StringIO()):
                run(sparse, output, positions, 2154, 1.0, mode="align", use_altitude=use_altitude,
                    align_method="consensus")
            report[use_altitude] = json.loads((output / "georef_stats.json").read_text())
        self.assertEqual(report[True]["inlier_count"], 24)
        self.assertEqual(report[False]["inlier_count"], 30)
        self.assertFalse(report[False]["outlier_images"])

    def test_tilt_method_corrects_pitch_of_a_straight_track(self):
        along = np.linspace(0, 100, 30)
        pitch = math.radians(4)
        local = np.stack([along * math.cos(pitch), 0.2 * np.sin(along / 7), along * math.sin(pitch)], axis=1)
        target = np.stack([along, 0.2 * np.sin(along / 7), np.zeros(30)], axis=1) + [1000, 2000, 50]
        sparse = self.root / "sparse"
        write_sparse(sparse, local)
        positions = self.write_positions(target)
        errors = {}
        for method in ("fit", "tilt"):
            output = self.root / f"georef_{method}"
            with contextlib.redirect_stdout(io.StringIO()):
                run(sparse, output, positions, 2154, 20.0, mode="align", vertical_method=method)
            aligned = pycolmap.Reconstruction(str(output))
            centers = np.array([aligned.images[i + 1].projection_center() for i in range(30)])
            errors[method] = float(np.abs(centers[:, 2] - target[:, 2]).max())
        self.assertGreater(errors["fit"], 3.0)
        self.assertLess(errors["tilt"], 0.1)

    def test_stop_with_bad_gps_counts_once_in_consensus(self):
        angle = np.arange(30) / 5
        moving = np.stack([30 * np.cos(angle), 30 * np.sin(angle), 0.1 * angle], axis=1)
        local = np.vstack([moving, np.tile(moving[-1], (60, 1))])
        target = local + [1000, 2000, 50]
        target[30:, :2] += [3.0, 0.0]
        sparse = self.root / "sparse"
        write_sparse(sparse, local)
        output = self.root / "georef"
        with contextlib.redirect_stdout(io.StringIO()):
            run(sparse, output, self.write_positions(target), 2154, 0.5, mode="align", align_method="consensus")
        report = json.loads((output / "georef_stats.json").read_text())
        self.assertEqual(report["inlier_count"], 30)
        self.assertEqual(report["distinct_position_count"], 31)
        self.assertEqual(len(report["duplicate_images"]), 59)
        self.assertLess(report["rmse_m"], 0.05)
        self.assertEqual(len(pycolmap.Reconstruction(str(output)).images), 30)

    def test_offset_mode_anchors_on_majority_offset_despite_one_sided_drift(self):
        angle = np.arange(60) / 8
        local = np.stack([30 * np.cos(angle), 30 * np.sin(angle), 0.1 * angle], axis=1)
        target = local + [1000, 2000, 50]
        target[:15, :2] += [2.0, 0.0]
        sparse = self.root / "sparse"
        write_sparse(sparse, local)
        errors, kept = {}, {}
        for align_method in ("consensus", "offset-mode"):
            output = self.root / f"georef_{align_method}"
            with contextlib.redirect_stdout(io.StringIO()):
                run(sparse, output, self.write_positions(target), 2154, 0.5, mode="align", align_method=align_method)
            aligned = pycolmap.Reconstruction(str(output))
            kept[align_method] = len(aligned.images)
            centers = np.array([aligned.images[i + 1].projection_center() for i in range(15, 60) if i + 1 in aligned.images])
            errors[align_method] = float(np.median(np.linalg.norm(centers[:, :2] - target[15:, :2], axis=1)))
        self.assertLess(errors["offset-mode"], 0.05)
        self.assertEqual(kept["offset-mode"], 60)
        self.assertEqual(kept["consensus"], 45)

    def test_check_accepts_sfm_on_positions_without_writing(self):
        sparse = self.root / "sparse"
        write_sparse(sparse, self.target)
        run(sparse, None, self.write_positions(self.target), 2154, 20.0)

    def test_spirula_frame_centred_on_registered_images_is_accepted_with_registered_mean(self):
        sparse = self.root / "sparse"
        write_sparse(sparse, self.target - self.target.mean(axis=0))
        positions = self.write_positions(self.target)
        with self.assertRaisesRegex(ValueError, "décalé de"):
            run(sparse, None, positions, 2154, 20.0)
        with contextlib.redirect_stdout(io.StringIO()):
            run(sparse, None, positions, 2154, 20.0, sparse_origin="registered-mean")
        output = self.root / "georef_spirula"
        with contextlib.redirect_stdout(io.StringIO()):
            run(sparse, output, positions, 2154, 20.0, mode="align", sparse_origin="registered-mean")
        aligned = pycolmap.Reconstruction(str(output))
        centers = np.array([aligned.images[i + 1].projection_center() for i in range(len(self.local))])
        np.testing.assert_allclose(centers, self.target, atol=1e-6)

    def test_check_accepted_registered_mean_sfm_is_written_in_enu_frame(self):
        sparse, output = self.root / "sparse", self.root / "georef_check"
        write_sparse(sparse, self.target - self.target.mean(axis=0))
        with contextlib.redirect_stdout(io.StringIO()):
            run(sparse, output, self.write_positions(self.target), 2154, 20.0, sparse_origin="registered-mean")
        aligned = pycolmap.Reconstruction(str(output))
        centers = np.array([aligned.images[i + 1].projection_center() for i in range(len(self.local))])
        np.testing.assert_allclose(centers, self.target, atol=1e-6)
        self.assertEqual(check_gauge(output / "gauge.txt", self.origin), [])

    def write_gauge_metric(self, sparse, metric):
        (sparse / "gauge.txt").write_text(f"oriented 1\nmetric {metric}\n")

    def test_fallback_realigns_non_metric_sfm_without_tolerance(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        write_sparse(sparse, self.target + [1.0, 0.0, 0.0])
        self.write_gauge_metric(sparse, 0)
        with contextlib.redirect_stdout(io.StringIO()):
            run(sparse, output, self.write_positions(self.target), 2154, 20.0, mode="fallback")
        stats = json.loads((output / "georef_stats.json").read_text())
        self.assertTrue(stats["fallback_applied"])
        self.assertFalse(stats["metric_frame"])
        aligned = pycolmap.Reconstruction(str(output))
        centers = np.array([aligned.images[i + 1].projection_center() for i in range(len(self.local))])
        np.testing.assert_allclose(centers, self.target, atol=1e-6)
        self.assertEqual(check_gauge(output / "gauge.txt", self.origin), [])
        self.assertIn("metric 1", (output / "gauge.txt").read_text())

    def test_fallback_still_rejects_shifted_metric_sfm(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        write_sparse(sparse, self.target + [1.0, 0.0, 0.0])
        self.write_gauge_metric(sparse, 1)
        with self.assertRaisesRegex(ValueError, "décalé de 1.00 m"):
            run(sparse, output, self.write_positions(self.target), 2154, 20.0, mode="fallback")
        self.assertFalse(output.exists())

    def test_fallback_without_gauge_behaves_like_check(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        write_sparse(sparse, self.target + [1.0, 0.0, 0.0])
        with self.assertRaisesRegex(ValueError, "décalé de"):
            run(sparse, output, self.write_positions(self.target), 2154, 20.0, mode="fallback")

    def test_check_accepts_small_yaw_about_cluster_far_from_enu_origin(self):
        sparse = self.root / "sparse"
        angle = np.radians(0.8)
        yaw = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
        centred = self.target - self.target.mean(axis=0)
        write_sparse(sparse, centred @ yaw)
        with contextlib.redirect_stdout(io.StringIO()):
            run(sparse, None, self.write_positions(self.target), 2154, 20.0, sparse_origin="registered-mean")

    def test_check_accepts_shift_below_configured_max_shift(self):
        sparse = self.root / "sparse"
        write_sparse(sparse, self.target + [1.0, 0.0, 0.0])
        with contextlib.redirect_stdout(io.StringIO()):
            run(sparse, None, self.write_positions(self.target), 2154, 20.0, max_shift=2.0)

    def test_check_rejects_sfm_shifted_by_more_than_50_cm(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        write_sparse(sparse, self.target + [1.0, 0.0, 0.0])
        with self.assertRaisesRegex(ValueError, "décalé de 1.00 m"):
            run(sparse, output, self.write_positions(self.target), 2154, 20.0)
        self.assertFalse(output.exists())

    @unittest.skipUnless(shutil.which("colmap"), "binaire colmap absent")
    def test_image_orientation_fixes_tilted_sfm_on_straight_street(self):
        self.check_tilted_street("image-orientation")

    @unittest.skipUnless(shutil.which("colmap"), "binaire colmap absent")
    def test_tilt_switches_to_image_orientation_on_straight_street(self):
        log = self.check_tilted_street("tilt")
        self.assertIn("image-orientation", log)

    def check_tilted_street(self, method):
        n = 120
        rng = np.random.default_rng(7)
        truth = np.c_[np.linspace(0, 800, n), rng.normal(0, 0.2, n), rng.normal(0, 0.1, n)]
        c, s_ = math.cos(math.radians(3)), math.sin(math.radians(3))
        tilt = np.array([[c, 0, s_], [0, 1, 0], [-s_, 0, c]])
        sfm = (tilt @ truth.T).T
        images = self.root / "images"
        images.mkdir()
        for i in range(n):
            (images / f"p{i}.jpg").write_bytes(b"")
        positions = self.root / "positions_street.txt"
        positions.write_text("# origin_lat 48.0\n# origin_lon 2.0\n# origin_alt 100\n" + "".join(
            f"p{i}.jpg {x:.4f} {y:.4f} {z:.4f}\n" for i, (x, y, z) in enumerate(truth + rng.normal(0, 0.3, truth.shape))))
        down, east = tilt @ np.array([0, 0, -1.0]), tilt @ np.array([0, 1.0, 0])
        rotation = np.vstack([east, down, np.cross(east, down)])
        camera = pycolmap.Camera(model="PINHOLE", width=16, height=16, params=[8, 8, 8, 8], camera_id=1)
        model = pycolmap.Reconstruction()
        model.add_camera_with_trivial_rig(camera)
        for i, center in enumerate(sfm):
            image = pycolmap.Image(name=f"p{i}.jpg", camera_id=1, image_id=i + 1, keypoints=np.array([[8., 8.]]))
            model.add_image_with_trivial_frame(image, pycolmap.Rigid3d(pycolmap.Rotation3d(rotation), -rotation @ center))
        sparse = self.root / "sparse_tilted"
        sparse.mkdir()
        model.write(str(sparse))
        output = self.root / "georef_oriented"
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            run(sparse, output, positions, 2154, 20.0, mode="align", vertical_method=method,
                colmap_bin="colmap", image_dir=images)
        aligned = pycolmap.Reconstruction(str(output))
        by_name = {image.name: image for image in aligned.images.values()}
        centers = np.array([by_name[f"p{i}.jpg"].projection_center() for i in range(n)])
        self.assertLess(float(np.median(np.linalg.norm(centers - truth, axis=1))), 0.5)
        return buffer.getvalue()

    def test_tilt_warns_when_roll_is_unobservable_and_images_are_missing(self):
        along = np.linspace(0, 100, 30)
        local = np.stack([along, 0.2 * np.sin(along / 7), np.zeros(30)], axis=1)
        sparse = self.root / "sparse_straight"
        write_sparse(sparse, local)
        positions = self.write_positions(local + [1000, 2000, 50])
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            run(sparse, self.root / "georef_straight", positions, 2154, 20.0, mode="align", vertical_method="tilt")
        self.assertIn("roulis du SfM n'est pas observable", buffer.getvalue())
        self.assertIn("tilt conservé", buffer.getvalue())

    @unittest.skipUnless(shutil.which("colmap"), "binaire colmap absent")
    def test_equirectangular_orientation_keeps_points_and_distances(self):
        from tools.georef.georef_gps import gravity_oriented_model
        n = 12
        images = self.root / "images_equi"
        images.mkdir()
        camera = pycolmap.Camera(model="EQUIRECTANGULAR", width=512, height=256, params=[512, 256], camera_id=1)
        model = pycolmap.Reconstruction()
        model.add_camera_with_trivial_rig(camera)
        for i in range(n):
            (images / f"p{i}.jpg").write_bytes(b"")
            image = pycolmap.Image(name=f"p{i}.jpg", camera_id=1, image_id=i + 1, keypoints=np.array([[8., 8.], [20., 20.]]))
            model.add_image_with_trivial_frame(image, pycolmap.Rigid3d(pycolmap.Rotation3d(np.eye(3)), np.array([i * 5., 0, 0])))
        for point in np.random.default_rng(1).normal(0, 5, (30, 3)):
            model.add_point3D(point, pycolmap.Track())
        with tempfile.TemporaryDirectory() as work:
            oriented = gravity_oriented_model(model, "colmap", "image-orientation", images, Path(work))
        self.assertEqual(len(oriented.points3D), 30)
        self.assertEqual(len(oriented.images), n)

    def test_manhattan_world_is_refused_for_equirectangular_sfm(self):
        from tools.georef.georef_gps import gravity_oriented_model
        camera = pycolmap.Camera(model="EQUIRECTANGULAR", width=512, height=256, params=[512, 256], camera_id=1)
        model = pycolmap.Reconstruction()
        model.add_camera_with_trivial_rig(camera)
        with self.assertRaisesRegex(ValueError, "manhattan-world exige"):
            gravity_oriented_model(model, "colmap", "manhattan-world", self.root, self.root / "work")

    def test_scale_check_flags_non_metric_sfm(self):
        rng = np.random.default_rng(5)
        truth = np.cumsum(rng.normal(0, 4, (60, 3)), axis=0)
        positions = self.root / "positions_scale.txt"
        positions.write_text("# origin_lat 48.0\n# origin_lon 2.0\n# origin_alt 100\n" +
                             "".join(f"p{i}.jpg {x} {y} {z}\n" for i, (x, y, z) in enumerate(truth)))
        for scale, flagged in ((1.0, False), (1.08, True)):
            sparse, output = self.root / f"sparse_{scale}", self.root / f"georef_{scale}"
            write_sparse(sparse, truth / scale)
            with contextlib.redirect_stdout(io.StringIO()):
                run(sparse, output, positions, 2154, 20.0, mode="align")
            stats = json.loads((output / "georef_stats.json").read_text())
            self.assertEqual(stats["scale_check"]["alert"], flagged)
            self.assertAlmostEqual(stats["scale_check"]["median"], scale, delta=0.01)

    def test_tilted_sfm_triggers_method_gap_alert(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        target = np.array([[0, 0, 0], [20, 0, 3], [40, 10, -2], [30, 30, 4], [5, 25, 1], [10, 5, 6]], float)
        target += [1000, 2000, 50]
        angle = np.radians(10)
        tilt = np.array([[1, 0, 0], [0, np.cos(angle), -np.sin(angle)], [0, np.sin(angle), np.cos(angle)]])
        local = ((target - [1000, 2000, 50]) / 2.0) @ tilt
        write_sparse(sparse, local)
        positions = self.write_positions(target)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            run(sparse, output, positions, 2154, 100.0, mode="align")
        stats = json.loads((output / "georef_stats.json").read_text())
        self.assertEqual(stats["alignment"], "sim3")
        self.assertTrue(stats["method_gap_alert"])
        self.assertGreater(stats["vertical_tilt_deg"], 5)
        self.assertIn("[GPS][ALERTE]", printed.getvalue())

    def test_quasi_straight_horizontal_trajectory_uses_known_vertical(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        along = np.arange(12) * 10.0
        target = np.column_stack([along, 0.02 * np.sin(along), 0.01 * np.cos(along)]) + [1000, 2000, 50]
        scale, yaw, offset = 0.5, np.radians(30), np.array([3.0, -7.0, 2.0])
        rotation = np.array([[np.cos(yaw), -np.sin(yaw), 0], [np.sin(yaw), np.cos(yaw), 0], [0, 0, 1]])
        local = (target - offset) @ rotation / scale
        write_sparse(sparse, local)
        run(sparse, output, self.write_positions(target), 2154, 20.0, mode="align")
        aligned = pycolmap.Reconstruction(str(output))
        centers = np.array([aligned.images[i + 1].projection_center() for i in range(len(local))])
        np.testing.assert_allclose(centers, target, atol=1e-6)
        self.assertEqual(json.loads((output / "georef_stats.json").read_text())["alignment"], "vertical")

    def test_outlier_image_is_reported_without_blocking(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        write_sparse(sparse, self.local)
        bad = self.target.copy()
        bad[0] += [200, 0, 0]
        with contextlib.redirect_stdout(io.StringIO()):
            run(sparse, output, self.write_positions(bad), 2154, 20.0, mode="align", align_method="consensus")
        stats = json.loads((output / "georef_stats.json").read_text())
        self.assertEqual(stats["outlier_images"], ["p0.jpg"])
        self.assertEqual(stats["inlier_count"], len(self.local) - 1)
        kept = pycolmap.Reconstruction(str(output))
        self.assertEqual(sorted(image.name for image in kept.images.values()), ["p1.jpg", "p2.jpg", "p3.jpg", "p4.jpg"])

    def test_too_few_inliers_are_rejected(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        write_sparse(sparse, self.local)
        bad = self.target.copy()
        bad[:3] += [200, 0, 0]
        with self.assertRaisesRegex(ValueError, "Recalage incohérent"):
            run(sparse, output, self.write_positions(bad), 2154, 20.0)
        self.assertFalse((output / "georef_stats.json").exists())

    def test_sparse_image_without_position_is_rejected(self):
        sparse, output = self.root / "sparse", self.root / "georef"
        write_sparse(sparse, self.local)
        partial = self.write_positions(self.target[:4])
        with self.assertRaisesRegex(ValueError, "sans position"):
            run(sparse, output, partial, 2154, 20.0)
        self.assertFalse((output / "georef_stats.json").exists())

    def test_positions_file_without_origin_header_is_rejected(self):
        path = self.root / "positions.txt"
        path.write_text("p0.jpg 0 0 0\n")
        with self.assertRaisesRegex(ValueError, "origin_lat"):
            run(self.root, self.root / "out", path, 2154, 20.0)

    def test_duplicate_or_malformed_lines_are_rejected(self):
        path = self.root / "positions.txt"
        path.write_text("p0.jpg 0 0 0\np0.jpg 1 1 1\n")
        with self.assertRaisesRegex(ValueError, "en double"):
            read_positions(path)
        path.write_text("p0.jpg 0 0\n")
        with self.assertRaisesRegex(ValueError, "attendu"):
            read_positions(path)


if __name__ == "__main__":
    unittest.main()
