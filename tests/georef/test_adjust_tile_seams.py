import contextlib
import io
import json
import shutil
from pathlib import Path
import tempfile
import unittest

import numpy as np

import pycolmap

from tools.export.filter_splats import SPLAT_DTYPE
from tools.georef import adjust_tile_seams as tool

ORIGIN = [48.8753176, 2.3408312, 34.35]
REFERENCE = {"type": "local_ENU", "units": "m", "axes": ["East", "North", "Up"],
             "origin_lat_lon_height": ORIGIN, "origin_projected": {"epsg": 2154}}


def write_sparse(folder, centers, first):
    camera = pycolmap.Camera(model="PINHOLE", width=16, height=16, params=[8, 8, 8, 8], camera_id=1)
    model = pycolmap.Reconstruction()
    model.add_camera_with_trivial_rig(camera)
    for index, center in enumerate(centers):
        image = pycolmap.Image(name=f"p{first + index}.jpg", camera_id=1, image_id=index + 1,
                               keypoints=np.array([[8., 8.]]))
        model.add_image_with_trivial_frame(image, pycolmap.Rigid3d(pycolmap.Rotation3d(np.eye(3)), -np.asarray(center)))
    folder.mkdir()
    model.write(str(folder))


def write_tile(splat_dir, colmap_dir, name, centers, splat_points, first=0):
    records = np.zeros(len(splat_points), dtype=SPLAT_DTYPE)
    records["position"] = splat_points
    records["scale"] = 0.1
    records["rgba"] = 255
    records["rotation"] = [255, 128, 128, 128]
    splat_dir.mkdir(exist_ok=True)
    (splat_dir / f"{name}.splat").write_bytes(records.tobytes())
    (splat_dir / f"{name}.metadata.json").write_text(json.dumps({"output_reference": REFERENCE}))
    colmap_dir.mkdir(exist_ok=True)
    write_sparse(colmap_dir / name, centers, first)


class AdjustTileSeamsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.splats, self.colmap = self.root / "splats", self.root / "colmap"
        rng = np.random.default_rng(0)
        track = np.column_stack([np.linspace(0, 60, 30), rng.normal(0, 3, 30), rng.normal(0, 0.2, 30)])
        self.shift = np.array([0.6, -0.4, 0.1])
        write_tile(self.splats, self.colmap, "a", track[:20], track[:20] + [0, 5, 0])
        write_tile(self.splats, self.colmap, "b", track[10:] + self.shift, track[10:] + self.shift + [0, 5, 0], first=10)
        self.track = track

    def tearDown(self):
        self.tmp.cleanup()

    def run_tool(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return tool.run(self.splats, self.colmap, self.root / "out", 2154, **kwargs)

    def test_translation_closes_the_gap_between_tiles(self):
        report = self.run_tool(anchor=1e-4)
        pair = report["pairs"]["a|b"]
        self.assertEqual(pair["shared_images"], 10)
        self.assertGreater(pair["before"]["median_xy_m"], 0.6)
        self.assertLess(pair["after"]["median_xy_m"], 0.01)
        a = np.frombuffer((self.root / "out/a.splat").read_bytes(), SPLAT_DTYPE)
        b = np.frombuffer((self.root / "out/b.splat").read_bytes(), SPLAT_DTYPE)
        gap = (b["position"][0] - a["position"][10]).astype(float)
        self.assertLess(np.linalg.norm(gap), 0.02)
        metadata = json.loads((self.root / "out/b.metadata.json").read_text())
        self.assertEqual(metadata["seam_adjustment"]["neighbors"], ["a"])

    def test_tile_with_several_sfm_models_uses_all_of_them(self):
        shutil.rmtree(self.colmap / "b")
        part = self.track[10:] + self.shift
        write_sparse(self.colmap / "b_model_0", part[:5], 10)
        write_sparse(self.colmap / "b_model_1", part[5:], 15)
        report = self.run_tool(anchor=1e-4)
        self.assertEqual(report["pairs"]["a|b"]["shared_images"], 10)
        self.assertLess(report["pairs"]["a|b"]["after"]["median_xy_m"], 0.01)

    def test_isolated_tiles_are_refused(self):
        with self.assertRaises(ValueError):
            tool.run(self.splats, self.colmap, self.root / "out", 2154, min_shared=50)

    def test_similarity_recovers_yaw(self):
        yaw = np.radians(0.5)
        rotation = np.array([[np.cos(yaw), -np.sin(yaw), 0], [np.sin(yaw), np.cos(yaw), 0], [0, 0, 1]])
        part = self.track[10:]
        rotated = (part - part.mean(axis=0)) @ rotation.T + part.mean(axis=0)
        for path in self.splats.glob("b.*"):
            path.unlink()
        shutil.rmtree(self.colmap / "b")
        write_tile(self.splats, self.colmap, "b", rotated, rotated, first=10)
        translation = self.run_tool(anchor=1e-4)["pairs"]["a|b"]["after"]["median_xy_m"]
        similarity = self.run_tool(model="similarity", anchor=1e-4, overwrite=True)["pairs"]["a|b"]["after"]["median_xy_m"]
        self.assertLess(similarity, 0.2 * translation)

    def test_rigid_recovers_tilt_that_similarity_cannot(self):
        rng = np.random.default_rng(3)
        track = np.column_stack([rng.uniform(0, 60, 40), rng.uniform(-15, 15, 40), rng.normal(0, 0.2, 40)])
        angle = np.radians(1.0)
        tilt = np.array([[1, 0, 0], [0, np.cos(angle), -np.sin(angle)], [0, np.sin(angle), np.cos(angle)]])
        for folder in (self.splats, self.colmap):
            shutil.rmtree(folder)
        write_tile(self.splats, self.colmap, "a", track[:25], track[:25])
        part = track[10:]
        tilted = (part - part.mean(axis=0)) @ tilt.T + part.mean(axis=0)
        write_tile(self.splats, self.colmap, "b", tilted, tilted, first=10)
        similarity = self.run_tool(model="similarity", anchor=0.05)["pairs"]["a|b"]["after"]["median_z_m"]
        rigid = self.run_tool(model="rigid", anchor=0.05, overwrite=True)["pairs"]["a|b"]["after"]["median_z_m"]
        self.assertGreater(similarity, 0.1)
        self.assertLess(rigid, 0.2 * similarity)
        a = np.frombuffer((self.root / "out/a.splat").read_bytes(), SPLAT_DTYPE)
        b = np.frombuffer((self.root / "out/b.splat").read_bytes(), SPLAT_DTYPE)
        self.assertLess(float(np.linalg.norm((b["position"][0] - a["position"][10]).astype(float))), 0.05)


if __name__ == "__main__":
    unittest.main()
