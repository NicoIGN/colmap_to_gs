import contextlib
import io
import json
import struct
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from plyfile import PlyData, PlyElement
from scipy.spatial.transform import Rotation

from tools.export import export_ply as export
from tools.export.filter_splats import (
    SPLAT_DTYPE, contextual_mask, load_camera_centres, load_sparse_points,
    planar_sparse_bbox_mask, sparse_bbox_mask, sparse_support_mask,
)


ROOT = Path(__file__).resolve().parents[2] / "tools/export"


def scene():
    x, y = np.meshgrid(np.linspace(-10, 10, 41), np.linspace(-5, 5, 21))
    road = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
    means = np.vstack((road, [9, 0, 0], [12, 0, 3], [0, 0, 1]))
    scales = np.tile([0.04, 0.04, 0.005], (len(means), 1))
    scales[-3:] = [2, 1, 0.005]
    return {
        "means": means, "scales": np.log(scales),
        "quats": np.tile([1.0, 0, 0, 0], (len(means), 1)),
        "opacity": np.zeros(len(means)), "dc": np.zeros((len(means), 3)),
    }


def write_points3d(path, points):
    with open(path, "wb") as stream:
        stream.write(struct.pack("<Q", len(points)))
        for index, xyz in enumerate(points):
            stream.write(struct.pack("<QdddBBBdQ", index, *xyz, 1, 2, 3, 0.5, 2))
            stream.write(struct.pack("<iiii", 0, 0, 1, 0))


def sparse_cloud():
    rng = np.random.default_rng(1)
    return rng.uniform([-10, -5, -0.5], [10, 5, 3], size=(500, 3))


class SparseBBoxTest(unittest.TestCase):
    def test_support_rejects_only_splats_isolated_from_sparse_and_splats(self):
        x, y = np.meshgrid(np.linspace(-10, 10, 81), np.linspace(-5, 5, 41))
        points = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
        cluster = np.column_stack((np.arange(9) * 1e-3, np.zeros(9), np.full(9, 4.0)))
        means = np.vstack(([[0, 0, 0.1], [5, 0, 4]], cluster))
        opacity = np.zeros(len(means))
        mask, report = sparse_support_mask(means, points, opacity=opacity)
        self.assertEqual(mask.tolist(), [False, True] + [False] * 9)
        self.assertEqual(report["unsupported"], 1)
        rotation = Rotation.from_euler("xyz", [0.4, 1.1, -0.3])
        for scale in (1e-5, 1e5):
            with self.subTest(scale=scale):
                transform = lambda x: (rotation.apply(x) + [4, -3, 2]) * scale
                actual, _ = sparse_support_mask(
                    transform(means), transform(points), opacity=opacity, batch_size=3,
                )
                np.testing.assert_array_equal(actual, mask)
        for factor in (0, float("nan")):
            with self.assertRaises(ValueError):
                sparse_support_mask(means, points, opacity=opacity, distance_factor=factor)

    def test_support_ignores_opacity_below_min_opacity(self):
        x, y = np.meshgrid(np.linspace(-10, 10, 81), np.linspace(-5, 5, 41))
        points = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
        means = np.array([[5, 0, 4], [-5, 0, 4]])
        mask, report = sparse_support_mask(
            means, points, opacity=np.array([0.0, 1.0]), min_opacity=0.5,
        )
        self.assertEqual(mask.tolist(), [False, True])
        self.assertEqual(report["tested"], 1)

    def test_isolated_sparse_point_is_discarded_before_support(self):
        x, y = np.meshgrid(np.linspace(-10, 10, 81), np.linspace(-5, 5, 41))
        plane = np.column_stack((x.ravel(), y.ravel(), np.zeros(x.size)))
        points = np.vstack((plane, [[0, 0, 4.0]]))
        means = np.vstack(([[0, 0, 4.5]], np.column_stack((np.full(9, 50.0), np.arange(9), np.full(9, 4.5)))))
        opacity = np.ones(len(means))
        mask, report = sparse_support_mask(means, points, opacity=opacity)
        self.assertEqual(mask[0], True)
        self.assertEqual(report["isolated_sparse_points"], 1)
        mask, _ = sparse_support_mask(
            means, points, opacity=opacity, isolation_factor=float("inf"),
        )
        self.assertEqual(mask[0], False)

    def test_sparse_bbox_outside_points_and_similarity_invariance(self):
        points = sparse_cloud()
        means = np.array([[0, 0, 0], [9.9, 4.9, 0], [25, 0, 0], [0, 0, 30], [10.5, 0, 0]])
        expected, report = sparse_bbox_mask(means, points)
        self.assertEqual(expected.tolist(), [False, False, True, True, False])
        self.assertEqual(report["outside_sparse_bbox"], 2)
        rotation = Rotation.from_euler("xyz", [0.3, 1.2, -0.7])
        for scale in (1e-5, 1e5):
            with self.subTest(scale=scale):
                transform = lambda x: rotation.apply(x) * scale + np.array([4, -1, 7]) * scale
                mask, _ = sparse_bbox_mask(transform(means), transform(points))
                np.testing.assert_array_equal(mask, expected)

    def test_margin_and_invalid_inputs(self):
        points = sparse_cloud()
        mask, _ = sparse_bbox_mask(np.array([[12, 0, 0]]), points, margin=0.2)
        self.assertFalse(mask[0])
        with self.assertRaises(ValueError):
            sparse_bbox_mask(np.zeros((1, 3)), points[:5])
        with self.assertRaises(ValueError):
            sparse_bbox_mask(np.zeros((1, 3)), points, margin=-1)
        with self.assertRaises(ValueError):
            sparse_bbox_mask(np.zeros((1, 3)), np.zeros((20, 3)))

    def test_planar_bbox_keeps_altitude_and_cleans_plan(self):
        angles = np.linspace(0, 2 * np.pi, 12, endpoint=False)
        centres = np.column_stack((15 * np.cos(angles), 15 * np.sin(angles), np.full(12, 1.6)))
        rng = np.random.default_rng(3)
        points = rng.uniform([-2, -2, 0], [2, 2, 10], size=(500, 3))
        means = np.array([[0, 0, 20], [0, 0, -3], [8, 0, 5], [0, 0, 50]])
        mask, report = planar_sparse_bbox_mask(means, points, centres)
        self.assertEqual(mask.tolist(), [False, False, True, False])
        self.assertLess(report["vertical_flatness"], 1e-3)
        np.testing.assert_allclose(np.abs(report["vertical_axis"]), [0, 0, 1], atol=1e-6)
        full, _ = sparse_bbox_mask(means, points)
        self.assertTrue(full[0])
        with self.assertRaises(ValueError):
            planar_sparse_bbox_mask(means, points, centres[:2])

    def test_camera_centres_reader_and_planar_cli(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            angles = np.linspace(0, 2 * np.pi, 4, endpoint=False)
            centres = np.column_stack((15 * np.cos(angles), 15 * np.sin(angles), np.full(4, 1.6)))
            images = root / "images.bin"
            with open(images, "wb") as stream:
                stream.write(struct.pack("<Q", len(centres)))
                for index, centre in enumerate(centres):
                    stream.write(struct.pack("<I4d3dI", index, 1, 0, 0, 0, *(-centre), 1))
                    stream.write(f"frame_{index}.jpg".encode() + b"\0")
                    stream.write(struct.pack("<Q", 2) + bytes(48))
            np.testing.assert_allclose(load_camera_centres(images), centres, atol=1e-12)
            s = scene()
            s["means"] = np.vstack((s["means"], [[0, 0, 20]], [[8, 0, 5]]))
            for key in ("scales", "quats", "opacity", "dc"):
                s[key] = np.concatenate((s[key], s[key][:2]))
            source, output = root / "raw.splat", root / "result.splat"
            export.write_world_splat(s, source, np.eye(4), np.eye(3), 1, 100)
            points = root / "p.bin"
            write_points3d(points, np.random.default_rng(4).uniform([-13, -6, -1], [13, 6, 4], (500, 3)))
            command = [sys.executable, str(ROOT / "filter_splats.py"), "--input", str(source),
                       "--output", str(output), "--sparse-points", str(points),
                       "--mode", "off", "--sparse-bbox-scope", "planar"]
            missing = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("--sparse-cameras", missing.stderr)
            result = subprocess.run(command + ["--sparse-cameras", str(images)],
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(output.with_suffix(".filter.json").read_text())
            self.assertEqual(report["sparse_bbox"]["scope"], "planar")
            self.assertEqual(report["applied_rejections"], report["sparse_bbox"]["outside_sparse_bbox"])
            kept = np.fromfile(output, dtype=SPLAT_DTYPE)["position"]
            self.assertTrue(np.any(np.all(kept == [0, 0, 20], axis=1)))

    def test_points3d_reader_skips_tracks(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "points3D.bin"
            write_points3d(path, sparse_cloud()[:7])
            np.testing.assert_allclose(load_sparse_points(path), sparse_cloud()[:7])
            path.write_bytes(path.read_bytes()[:-3])
            with self.assertRaisesRegex(ValueError, "tronqué"):
                load_sparse_points(path)


class ContextualFilterTest(unittest.TestCase):
    def test_guard_applies_to_invalid_and_opacity_in_all_modes(self):
        for mode in ("off", "diagnostic", "apply"):
            for category in ("invalid", "opacity"):
                with self.subTest(mode=mode, category=category):
                    s = {key: value[:100].copy() for key, value in scene().items()}
                    if category == "invalid":
                        s["means"][:21] = np.nan
                    else:
                        s["opacity"][:21] = -100
                    with contextlib.redirect_stdout(io.StringIO()), \
                            self.assertRaisesRegex(ValueError, "21/100"):
                        export.clean_gaussians(
                            s, None, None, 100, world_scale=1, min_opacity=0.1,
                            filter_mode=mode, large_filter=False,
                        )

    def test_guard_excludes_bbox_but_rejects_empty_output(self):
        s = scene()
        n = len(s["means"])
        bbox = np.zeros(n, dtype=bool)
        bbox[: n // 2] = True
        with patch.object(export, "bbox_support_mask", return_value=(bbox, {})), \
                contextlib.redirect_stdout(io.StringIO()):
            kept, _, report = export.clean_gaussians(
                s, np.array([[-1, -1, -1], [1, 1, 1]]), 0, 100,
                world_scale=1, filter_mode="apply", large_filter=False, return_rejected=True,
            )
        self.assertEqual(len(kept["means"]), n - int(bbox.sum()))
        self.assertEqual(report["removal_guard"]["guarded_rejections"], 0)
        with patch.object(export, "bbox_support_mask", return_value=(np.ones(n, dtype=bool), {})), \
                contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(ValueError, "supprimerait tous les splats"):
            export.clean_gaussians(
                s, np.zeros((2, 3)), 0, 100, world_scale=1,
                filter_mode="apply", large_filter=False,
            )

    def test_guard_combines_invalid_opacity_and_applied_shape(self):
        s = {key: value[:100].copy() for key, value in scene().items()}
        s["means"][:10] = np.nan
        s["opacity"][10:15] = -100
        shape = np.zeros(85, dtype=bool)
        shape[:5] = True
        with patch.object(export, "shape_isolation_mask", return_value=(shape, {})), \
                contextlib.redirect_stdout(io.StringIO()):
            _, _, report = export.clean_gaussians(
                s, None, None, 100, world_scale=1, min_opacity=0.1,
                filter_mode="apply", large_filter=False, return_rejected=True,
                max_aspect_ratio=20, isolation_factor=5,
            )
            self.assertEqual(report["removal_guard"]["guarded_rejections"], 20)
            shape[5] = True
            with self.assertRaisesRegex(ValueError, "21/100"):
                export.clean_gaussians(
                    s, None, None, 100, world_scale=1, min_opacity=0.1,
                    filter_mode="apply", large_filter=False,
                    max_aspect_ratio=20, isolation_factor=5,
                )
            _, _, diagnostic = export.clean_gaussians(
                s, None, None, 100, world_scale=1, min_opacity=0.1,
                filter_mode="diagnostic", large_filter=False, return_rejected=True,
                max_aspect_ratio=20, isolation_factor=5,
            )
            self.assertEqual(diagnostic["removal_guard"]["guarded_rejections"], 15)

    def test_guard_counts_large_and_shape_union_without_bbox(self):
        s = {key: value[:100].copy() for key, value in scene().items()}
        s["means"][:10] = np.nan
        s["opacity"][10:15] = -100
        large = np.zeros(85, dtype=bool)
        large[2:5] = True
        shape = np.zeros(85, dtype=bool)
        shape[:3] = True
        bbox = np.zeros(85, dtype=bool)
        bbox[10:50] = True
        with patch.object(export, "contextual_mask", side_effect=lambda *a, **kw: (large.copy(), {})), \
                patch.object(export, "shape_isolation_mask", return_value=(shape, {})), \
                patch.object(export, "bbox_support_mask", return_value=(bbox, {})), \
                contextlib.redirect_stdout(io.StringIO()):
            options = dict(
                world_scale=1, min_opacity=0.1, max_aspect_ratio=20,
                isolation_factor=5, return_rejected=True,
            )
            _, _, report = export.clean_gaussians(s, np.zeros((2, 3)), 0, 100, filter_mode="apply", **options)
            self.assertEqual(report["removal_guard"]["guarded_rejections"], 20)
            self.assertEqual(report["removal_guard"]["large_applied"], 3)
            self.assertEqual(report["removal_guard"]["shape_applied"], 3)
            large[5] = True
            with self.assertRaisesRegex(ValueError, "21/100"):
                export.clean_gaussians(s, np.zeros((2, 3)), 0, 100, filter_mode="apply", **options)
            _, _, diagnostic = export.clean_gaussians(
                s, np.zeros((2, 3)), 0, 100, filter_mode="diagnostic", **options,
            )
            self.assertEqual(diagnostic["removal_guard"]["guarded_rejections"], 15)
            self.assertEqual(diagnostic["removal_guard"]["large_applied"], 0)

    def test_guard_rejects_large_alone_over_limit(self):
        s = {key: value[:100].copy() for key, value in scene().items()}
        large = np.zeros(100, dtype=bool)
        large[:21] = True
        with patch.object(export, "contextual_mask", return_value=(large, {})), \
                contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(ValueError, "21/100"):
            export.clean_gaussians(s, None, None, 100, world_scale=1, filter_mode="apply")

    def test_surface_protection_can_be_disabled(self):
        s = scene()
        mask, report = contextual_mask(
            s["means"], s["scales"], s["quats"], preserve_supported=False,
        )
        self.assertEqual(np.flatnonzero(mask).tolist(), [len(mask) - 3, len(mask) - 2])
        self.assertEqual(report["supported_large"], 0)
        self.assertEqual(report["proposed_rejections"], 2)

    def test_disabling_large_filter_preserves_bbox_rejection(self):
        s = scene()
        points = np.array([[-10, -5, -1], [10, 5, 1]])
        expected, _ = export.bbox_support_mask(s["means"], s["scales"], s["quats"], points)
        with contextlib.redirect_stdout(io.StringIO()):
            kept, rejected, report = export.clean_gaussians(
                s, points, 0, 100, world_scale=1, large_filter=False,
                filter_mode="apply", max_removal_fraction=1, return_rejected=True,
            )
        np.testing.assert_array_equal(rejected["means"], s["means"][expected])
        np.testing.assert_array_equal(kept["means"], s["means"][~expected])
        self.assertEqual(report["proposed_rejections"], 0)
        self.assertFalse(report["large_filter"])

    def test_large_road_supported_and_interior_large_kept_parasite_rejected(self):
        s = scene()
        mask, report = contextual_mask(s["means"], s["scales"], s["quats"])
        self.assertEqual(np.flatnonzero(mask).tolist(), [len(mask) - 2])
        self.assertEqual(report["large"], 3)
        self.assertEqual(report["peripheral_large"], 2)
        self.assertEqual(report["supported_large"], 1)

    def test_similarity_invariance_and_batch_independence(self):
        s = scene()
        rotation = Rotation.from_euler("xyz", [0.4, -0.8, 1.1])
        expected, _ = contextual_mask(s["means"], s["scales"], s["quats"])
        for scale in (1e-6, 1, 1e6):
            with self.subTest(scale=scale):
                means = rotation.apply(s["means"]) * scale + np.array([3, -2, 5]) * scale
                q = (rotation * Rotation.from_quat(s["quats"][:, [1, 2, 3, 0]])).as_quat()
                mask, _ = contextual_mask(
                    means, s["scales"] + np.log(scale), q[:, [3, 0, 1, 2]],
                    batch_size=13,
                )
                np.testing.assert_array_equal(mask, expected)

    def test_subsampled_reference_is_deterministic(self):
        s = scene()
        first, _ = contextual_mask(s["means"], s["scales"], s["quats"],
                                  reference_limit=200, batch_size=17)
        second, _ = contextual_mask(s["means"], s["scales"], s["quats"],
                                   reference_limit=200, batch_size=100)
        np.testing.assert_array_equal(first, second)
        self.assertFalse(first[-3])
        self.assertTrue(first[-2])

    def test_size_alone_does_not_remove_boundary_surface(self):
        s = scene()
        s["means"][-2] = [9.5, 0, 0]
        mask, _ = contextual_mask(s["means"], s["scales"], s["quats"])
        self.assertFalse(mask.any())
        # A large flat splat normal to the road is not supported by it.
        s["quats"][-2] = Rotation.from_euler("x", 90, degrees=True).as_quat()[[3, 0, 1, 2]]
        mask, _ = contextual_mask(s["means"], s["scales"], s["quats"])
        self.assertTrue(mask[-2])

    def test_local_size_reference_not_global(self):
        s = scene()
        s["scales"][s["means"][:, 0] > 4] = np.log([0.5, 0.5, 0.005])
        s["scales"][-2] = np.log([2, 1, 0.005])
        mask, _ = contextual_mask(s["means"], s["scales"], s["quats"])
        self.assertFalse(mask[-2])  # Four times local size, not "large".

    def test_degenerate_scenes_and_invalid_inputs(self):
        for count in (1, 30):
            s = {k: v[:count].copy() for k, v in scene().items()}
            s["means"][:] = 0
            mask, report = contextual_mask(s["means"], s["scales"], s["quats"])
            self.assertFalse(mask.any())
            self.assertIn("warning", report)
        s = scene()
        s["means"][:, 1:] = 0
        mask, report = contextual_mask(s["means"], s["scales"], s["quats"])
        self.assertFalse(mask.any())
        self.assertIn("warning", report)
        s = scene()
        for factor in (0, 1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                contextual_mask(s["means"], s["scales"], s["quats"], size_factor=factor)
        s["quats"][0] = 0
        with self.assertRaisesRegex(ValueError, "Quaternion nul"):
            contextual_mask(s["means"], s["scales"], s["quats"])

    def test_exporter_default_diagnoses_without_bbox_or_size_removal(self):
        s = scene()
        with contextlib.redirect_stdout(io.StringIO()):
            result, rejected, report = export.clean_gaussians(
                s, None, 0.01, 100,
                world_scale=1, return_rejected=True,
            )
        self.assertEqual(len(result["means"]), len(s["means"]))
        self.assertEqual(len(rejected["means"]), 1)
        self.assertEqual(report["mode"], "diagnostic")
        # Invalid attributes are still removed, not silently retained.
        s["means"][0] = np.nan
        with contextlib.redirect_stdout(io.StringIO()):
            result = export.clean_gaussians(s, None, None, 100, world_scale=1, filter_mode="off")
        self.assertEqual(len(result["means"]), len(s["means"]) - 1)

    def test_binary_cli_diagnostic_apply_and_guard_preserve_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, output = root / "raw.splat", root / "result.splat"
            s = scene()
            export.write_world_splat(s, source, np.eye(4), np.eye(3), 1, 100)
            original = source.read_bytes()
            command = [sys.executable, str(ROOT / "filter_splats.py"),
                       "--input", str(source), "--output", str(output)]
            diagnostic = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(diagnostic.returncode, 0, diagnostic.stderr)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(output.with_suffix(".rejected.splat").stat().st_size, 32)
            report = json.loads(output.with_suffix(".filter.json").read_text())
            self.assertEqual(report["applied_rejections"], 0)
            applied = subprocess.run(command + ["--mode", "apply", "--overwrite"],
                                     capture_output=True, text=True, timeout=30)
            self.assertEqual(applied.returncode, 0, applied.stderr)
            self.assertEqual(output.stat().st_size, len(original) - 32)
            records = np.fromfile(output, dtype=SPLAT_DTYPE)
            self.assertFalse(np.any(np.all(records["position"] == [12, 0, 3], axis=1)))
            guarded = subprocess.run(command + ["--mode", "apply", "--max-removal-fraction", "0",
                                               "--overwrite"],
                                     capture_output=True, text=True, timeout=30)
            self.assertEqual(guarded.returncode, 0, guarded.stderr)
            self.assertIn("filtre ignoré", guarded.stdout)
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(source.read_bytes(), original)
            same_path = subprocess.run([*command[:command.index("--output")], "--output", str(source),
                                        "--overwrite"], capture_output=True, text=True, timeout=30)
            self.assertNotEqual(same_path.returncode, 0)
            self.assertEqual(source.read_bytes(), original)

    def test_binary_cli_sparse_bbox_applies_independently(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, output, points = root / "raw.splat", root / "result.splat", root / "p.bin"
            s = scene()
            s["opacity"] = np.full(len(s["means"]), 3.0)
            s["means"] = np.vstack((s["means"], [[200, 0, 0]]))
            for key in ("scales", "quats", "opacity", "dc"):
                s[key] = np.concatenate((s[key], s[key][:1]))
            export.write_world_splat(s, source, np.eye(4), np.eye(3), 1, 100)
            cloud = np.random.default_rng(2).uniform([-13, -6, -1], [13, 6, 4], (500, 3))
            write_points3d(points, cloud)
            command = [sys.executable, str(ROOT / "filter_splats.py"), "--input", str(source),
                       "--output", str(output), "--sparse-points", str(points)]
            result = subprocess.run(command, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            records = np.fromfile(output, dtype=SPLAT_DTYPE)
            self.assertEqual(len(records), len(s["means"]) - 1)
            self.assertFalse(np.any(records["position"][:, 0] == 200))
            report = json.loads(output.with_suffix(".filter.json").read_text())
            self.assertEqual(report["sparse_bbox"]["outside_sparse_bbox"], 1)
            self.assertEqual(report["applied_rejections"], 1)
            self.assertEqual(report["contextual_input"], len(s["means"]) - 1)
            self.assertGreaterEqual(report["proposed_rejections"], 2)
            support_command = command + [
                "--overwrite", "--mode", "off", "--sparse-bbox-mode", "off",
                "--sparse-support-mode", "diagnostic",
            ]
            diagnostic = subprocess.run(support_command, capture_output=True, text=True, timeout=30)
            self.assertEqual(diagnostic.returncode, 0, diagnostic.stderr)
            self.assertEqual(output.read_bytes(), source.read_bytes())
            report = json.loads(output.with_suffix(".filter.json").read_text())
            self.assertGreater(report["sparse_support"]["unsupported"], 0)
            applied = subprocess.run(
                support_command + ["--sparse-support-mode", "apply"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(applied.returncode, 0, applied.stderr)
            self.assertEqual(
                output.stat().st_size,
                source.stat().st_size - 32 * report["sparse_support"]["unsupported"],
            )
            write_points3d(points, sparse_cloud() + 1000)
            failed = subprocess.run(command + ["--overwrite"], capture_output=True, text=True,
                                    timeout=30)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("repère", failed.stderr)

    def test_new_exporter_cli_writes_diagnostics_without_retraining(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            s = scene()
            fields = [
                ("means", ["x", "y", "z"]), ("scales", [f"scale_{i}" for i in range(3)]),
                ("quats", [f"rot_{i}" for i in range(4)]),
                ("dc", [f"f_dc_{i}" for i in range(3)]),
            ]
            vertex = np.zeros(len(s["means"]), dtype=[
                (name, "<f4") for _, names in fields for name in names
            ] + [("opacity", "<f4")])
            for key, names in fields:
                for i, name in enumerate(names):
                    vertex[name] = s[key][:, i]
            source = root / "scene.ply"
            PlyData([PlyElement.describe(vertex, "vertex")]).write(source)
            points = root / "points.bin"
            write_points3d(points, sparse_cloud())
            transform = root / "transform.json"
            transform.write_text(json.dumps({"transform": np.eye(4).tolist(), "scale": 1}))
            output = root / "scene.splat"
            result = subprocess.run([
                sys.executable, str(ROOT / "export_ply.py"), "--in-ply", str(source),
                "--points", str(points), "--transform", str(transform), "--out-ply", str(output),
            ], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(output.stat().st_size, len(s["means"]) * 32)
            rejected_size = output.with_suffix(".rejected.splat").stat().st_size
            self.assertGreater(rejected_size, 0)
            self.assertEqual(rejected_size % 32, 0)
            for options, count in (
                (["--no-bbox-filter"], 1),
                (["--no-bbox-filter", "--no-surface-protection"], 2),
                (["--no-bbox-filter", "--no-large-filter"], 0),
            ):
                with self.subTest(options=options):
                    result = subprocess.run([
                        sys.executable, str(ROOT / "export_ply.py"), "--input", str(source),
                        "--points", str(points), "--transform", str(transform),
                        "--output", str(output), "--overwrite", *options,
                    ], capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertEqual(output.with_suffix(".rejected.splat").stat().st_size, count * 32)
                    report = json.loads(output.with_suffix(".filter.json").read_text())
                    self.assertNotIn("bbox", report)


if __name__ == "__main__":
    unittest.main()
