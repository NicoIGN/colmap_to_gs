import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]


class GridConfigTest(unittest.TestCase):
    def run_grid(self, source, extra, *options, prepare=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        if prepare:
            prepare(root)
        config = root / "config.sh"
        config.write_text(
            f'OUTPUT_DIR="{root / "output"}"\n'
            'SPLIT_NUM_BLOCKS=1\nNUM_CPUS=1\nNUM_GPUS=1\n'
            'GRID_TILE_SIZE=100\n' + extra
        )
        env = os.environ.copy()
        env.pop("PANORAMAX_BBOX", None)
        result = subprocess.run(
            ["bash", str(REPO / f"scripts/launch_{source}_to_3dgs.sh"),
             str(config), "--grid", *options],
            capture_output=True, text=True, timeout=30, env=env,
        )
        return result, root

    def prepare_model_splats(self, root, selected=(0, 1), different_gauges=False, models_done=True):
        from pyproj import Transformer

        (root / "images").mkdir()
        tile = root / "output/grid/work/tile_000_000"
        (tile / "images").mkdir(parents=True)
        run = tile / "run"
        (run / "sfm").mkdir(parents=True)
        (run / "sfm/representative_models.json").write_text(json.dumps({"selected": selected}))
        if models_done:
            (run / ".models_done").touch()
        lon, lat = Transformer.from_crs(2154, 4326, always_xy=True).transform(651050, 6861050)
        reference = {
            "type": "local_ENU",
            "origin_lat_lon_height": [lat, lon, 0.0],
            "origin_projected": {"epsg": 2154},
        }
        for index in selected:
            model = run / f"models/{index}"
            (model / "georef/0").mkdir(parents=True)
            (model / "georef/0/gauge.txt").write_text(
                f"origin_lat {lat}\norigin_lon {lon}\n"
                f"origin_alt {index if different_gauges else 0}\n"
            )
            positions = (0, 1000) if index == 0 else (10,)
            (model / "tile_000_000.splat").write_bytes(b"".join(
                struct.pack("<6f8B", x, 0, 0, 0.01, 0.01, 0.01,
                            255, 255, 255, 255, 255, 128, 128, 128)
                for x in positions
            ))
            (model / "tile_000_000.metadata.json").write_text(json.dumps({
                "output_reference": reference,
            }))
        spirula = root / "spirula"
        spirula.write_text(f'#!/bin/sh\ntouch "{root / "training_called"}"\nexit 9\n')
        spirula.chmod(0o755)

    def merge_config(self):
        return (
            'GRID_BBOX="651000,6861000,651100,6861100"\n'
            'SFM_IMAGES_DIR="$(dirname -- "${BASH_SOURCE[0]}")/images"\n'
            'SPIRULA_BIN="$(dirname -- "${BASH_SOURCE[0]}")/spirula"\n'
            'SFM_MASKS=off\nTRAIN_MASKS=off\n'
        )

    def test_merge_only_finishes_multimodel_tile_without_training(self):
        for selected, models_done in (((0, 1), True), ((0, 1), False), ((1,), True)):
            with self.subTest(selected=selected, models_done=models_done):
                result, root = self.run_grid(
                    "images", self.merge_config(), "--merge-only",
                    prepare=lambda root: self.prepare_model_splats(root, selected, models_done=models_done),
                )
                grid = root / "output/grid"
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr
                                 + (grid / "work/tile_000_000/tile.log").read_text())
                merged = json.loads((grid / "work/tile_000_000/run/tile_000_000.metadata.json").read_text())
                clipped = json.loads((grid / "splats/tile_000_000.metadata.json").read_text())
                self.assertTrue(merged["georeferenced"])
                self.assertEqual(merged["name"], "tile_000_000")
                self.assertEqual(clipped["output_reference"], merged["output_reference"])
                self.assertEqual((grid / "splats/tile_000_000.splat").stat().st_size,
                                 32 * len(selected))
                self.assertFalse((root / "training_called").exists())

    def test_cleanup_runs_after_grid_clip_not_after_model_training(self):
        result, root = self.run_grid(
            "images", self.merge_config() + "PIPELINE_CLEANUP_ON_SUCCESS=true\n",
            "--merge-only", prepare=self.prepare_model_splats,
        )
        grid = root / "output/grid"
        tile = grid / "work/tile_000_000"
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + (tile / "tile.log").read_text())
        self.assertFalse((tile / "run").exists())
        self.assertEqual((grid / "splats/tile_000_000.splat").stat().st_size, 64)
        self.assertTrue((grid / "splats/tile_000_000.metadata.json").is_file())
        self.assertTrue((tile / "logs/artifacts/run/logs/merge-all.log").is_file())

    def test_merge_only_fails_on_missing_model_splat_without_training(self):
        def prepare(root):
            self.prepare_model_splats(root)
            (root / "output/grid/work/tile_000_000/run/models/1/tile_000_000.splat").unlink()

        result, root = self.run_grid("images", self.merge_config(), "--merge-only", prepare=prepare)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Splat absent pour le modèle 1",
                      (root / "output/grid/work/tile_000_000/tile.log").read_text())
        self.assertFalse((root / "training_called").exists())

    def test_slurm_merge_only_skips_preparation_and_forwards_option(self):
        def prepare(root):
            (root / "images").mkdir()
            sbatch = root / "sbatch"
            sbatch.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{root / "submitted"}"\necho 123\n')
            sbatch.chmod(0o755)

        result, root = self.run_grid(
            "images", self.merge_config()
            + 'SLURM_PARTITION=test\nPATH="$(dirname -- "${BASH_SOURCE[0]}"):$PATH"\n',
            "--merge-only", "--slurm", prepare=prepare,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        submitted = (root / "submitted").read_text()
        self.assertIn("--merge-only", submitted)
        self.assertIn('--tile "$SLURM_ARRAY_TASK_ID"', submitted)
        self.assertNotIn("grid-prep", submitted)

    def test_merge_only_preserves_rejection_of_different_model_frames(self):
        result, root = self.run_grid(
            "images", self.merge_config(), "--merge-only",
            prepare=lambda root: self.prepare_model_splats(root, different_gauges=True),
        )
        self.assertNotEqual(result.returncode, 0)
        log = (root / "output/grid/work/tile_000_000/tile.log").read_text()
        self.assertIn("repères différents", log)
        self.assertFalse((root / "output/grid/splats/tile_000_000.splat").exists())
        self.assertFalse((root / "training_called").exists())

    def test_merge_only_rejects_redo_and_panoramax(self):
        for source, options in (("images", ("--redo",)), ("panoramax", ())):
            with self.subTest(source=source):
                result, root = self.run_grid(source, "", "--merge-only", *options)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("--merge-only", result.stderr)
                self.assertFalse((root / "output").exists())

    def test_panoramax_bbox_is_rejected_even_when_empty(self):
        for value in ('"651000,6861000,652000,6862000"', '""'):
            for options in (("--plan-only",), ("--slurm",), ()):
                with self.subTest(value=value, options=options):
                    result, root = self.run_grid(
                        "panoramax",
                        f'GRID_BBOX="651000,6861000,651100,6861100"\nPANORAMAX_BBOX={value}\n',
                        *options,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("PANORAMAX_BBOX", result.stderr)
                    self.assertIn("GRID_BBOX", result.stderr)
                    self.assertFalse((root / "output").exists())

    def test_panoramax_grid_requires_grid_bbox(self):
        for bbox in ("", 'GRID_BBOX=""\n'):
            for options in (("--plan-only",), ("--slurm",), ()):
                with self.subTest(bbox=bbox, options=options):
                    result, root = self.run_grid("panoramax", bbox, *options)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("GRID_BBOX", result.stderr)
                    self.assertFalse((root / "output").exists())

    def test_panoramax_grid_accepts_grid_bbox_without_panoramax_bbox(self):
        result, root = self.run_grid(
            "panoramax", 'GRID_BBOX="651000,6861000,651100,6861100"\n', "--plan-only"
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((root / "output/grid/manifest.json").is_file())


if __name__ == "__main__":
    unittest.main()
