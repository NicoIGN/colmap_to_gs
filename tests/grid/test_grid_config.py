import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]
EXPORT_SPLAT_NAME = "scene.splat"
TILE_SPLAT = f"{Path(EXPORT_SPLAT_NAME).stem}_tile_000_000"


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
            'GRID_TILE_SIZE=100\n' + f'EXPORT_SPLAT_NAME="{EXPORT_SPLAT_NAME}"\n' + extra
        )
        env = os.environ.copy()
        env.pop("BBOX", None)
        result = subprocess.run(
            ["bash", str(REPO / f"scripts/launch_{source}_to_3dgs.sh"),
             str(config), "--grid", *options],
            capture_output=True, text=True, timeout=30, env=env,
        )
        return result, root

    def test_existing_incompatible_grid_is_not_overwritten(self):
        old = {
            "epsg": 2154,
            "tiles": [{"id": "tile_000_000", "core": [0, 0, 100, 100],
                       "compute": [0, 0, 100, 100]}],
        }
        def prepare(root):
            grid = root / "output/grid"
            (grid / "work/tile_000_000").mkdir(parents=True)
            (grid / "manifest.json").write_text(json.dumps(old))

        result, root = self.run_grid(
            "images",
            'SFM_IMAGES_DIR="$(dirname -- "${BASH_SOURCE[0]}")/images"\n'
            'GRID_BBOX="0,0,200,200"\nGRID_OVERLAP=1\n',
            "--plan-only",
            prepare=lambda root: (prepare(root), (root / "images").mkdir()),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Grille existante incompatible", result.stderr)
        self.assertEqual(json.loads((root / "output/grid/manifest.json").read_text()), old)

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
            (model / f"{TILE_SPLAT}.splat").write_bytes(b"".join(
                struct.pack("<6f8B", x, 0, 0, 0.01, 0.01, 0.01,
                            255, 255, 255, 255, 255, 128, 128, 128)
                for x in positions
            ))
            (model / f"{TILE_SPLAT}.metadata.json").write_text(json.dumps({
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
                merged = json.loads((grid / f"work/tile_000_000/run/{TILE_SPLAT}.metadata.json").read_text())
                clipped = json.loads((grid / f"splats/{TILE_SPLAT}.metadata.json").read_text())
                self.assertTrue(merged["georeferenced"])
                self.assertEqual(merged["name"], TILE_SPLAT)
                self.assertEqual(clipped["output_reference"], merged["output_reference"])
                self.assertEqual((grid / f"splats/{TILE_SPLAT}.splat").stat().st_size,
                                 32 * len(selected))
                report = json.loads((grid / f"splats/{TILE_SPLAT}.pipeline_report.json").read_text())
                self.assertEqual(report["runs"][-1]["status"], "completed")
                self.assertEqual(report["runs"][-1]["source_workspace"], "run")
                self.assertFalse((root / "training_called").exists())
                tile_conf = (grid / "work/tile_000_000/tile.conf").read_text()
                self.assertNotIn("PANORAMAX_", tile_conf)

    def test_grid_tile_keeps_its_initialization_sparse_under_tile_prefix(self):
        def prepare(root):
            self.prepare_model_splats(root)
            for index in (0, 1):
                block = root / f"output/grid/work/tile_000_000/run/models/{index}/blocks/block_000"
                block.mkdir(parents=True)
                for name in ("cameras", "images", "points3D"):
                    (block / f"{name}.bin").write_bytes(f"{name}-{index}".encode())

        result, root = self.run_grid(
            "images", self.merge_config() + "PIPELINE_CLEANUP_ON_SUCCESS=true\n",
            "--merge-only", prepare=prepare,
        )
        colmap = root / "output/grid/colmap"
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for index in (0, 1):
            for name in ("cameras", "images", "points3D"):
                self.assertEqual((colmap / f"{TILE_SPLAT}_model_{index}" / f"{name}.bin").read_text(), f"{name}-{index}")

    def test_cleanup_runs_after_grid_clip_not_after_model_training(self):
        result, root = self.run_grid(
            "images", self.merge_config() + "PIPELINE_CLEANUP_ON_SUCCESS=true\n",
            "--merge-only", prepare=self.prepare_model_splats,
        )
        grid = root / "output/grid"
        tile = grid / "work/tile_000_000"
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + (tile / "tile.log").read_text())
        self.assertFalse((tile / "run").exists())
        self.assertEqual((grid / f"splats/{TILE_SPLAT}.splat").stat().st_size, 64)
        self.assertTrue((grid / f"splats/{TILE_SPLAT}.metadata.json").is_file())
        self.assertTrue((tile / "logs/artifacts/run/logs/merge-all.log").is_file())
        self.assertTrue((grid / f"splats/{TILE_SPLAT}.pipeline_report.json").is_file())

    def test_grid_accepts_export_name_without_splat_extension(self):
        result, root = self.run_grid(
            "images", self.merge_config() + 'EXPORT_SPLAT_NAME="scene"\n',
            "--merge-only", prepare=self.prepare_model_splats,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((root / "output/grid/splats" / f"{TILE_SPLAT}.splat").is_file())

    def test_multimodel_reports_are_published_and_recovered_from_cleanup_archive(self):
        from tools.libs.python.pipeline_report import update

        model_ids = []
        def prepare(root):
            self.prepare_model_splats(root)
            run = root / "output/grid/work/tile_000_000/run"
            for index in (0, 1):
                model = run / f"models/{index}"
                run_id = update(model, "start", name=f"model-{index}")
                update(model, "phase", run_id=run_id, phase="training")
                update(model, "finish", run_id=run_id)
                model_ids.append(run_id)

        result, root = self.run_grid(
            "images", self.merge_config() + "PIPELINE_CLEANUP_ON_SUCCESS=true\n",
            "--merge-only", prepare=prepare,
        )
        grid = root / "output/grid"
        tile = grid / "work/tile_000_000"
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + (tile / "tile.log").read_text())
        report_file = grid / f"splats/{TILE_SPLAT}.pipeline_report.json"
        report = json.loads(report_file.read_text())
        sources = {run["source_workspace"] for run in report["runs"]}
        self.assertEqual(sources, {"run", "run/models/0", "run/models/1"})
        self.assertTrue(set(model_ids).issubset({run["id"] for run in report["runs"]}))
        self.assertFalse((tile / "run").exists())

        report_file.unlink()
        resumed = subprocess.run(
            ["bash", str(REPO / "scripts/launch_images_to_3dgs.sh"), str(root / "config.sh"),
             "--grid", "--merge-only"], capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr + (tile / "tile.log").read_text())
        recovered = json.loads(report_file.read_text())
        self.assertEqual({r["id"] for r in recovered["runs"]}, {r["id"] for r in report["runs"]})
        self.assertFalse((root / "training_called").exists())

    def test_merge_only_fails_on_missing_model_splat_without_training(self):
        def prepare(root):
            self.prepare_model_splats(root)
            (root / f"output/grid/work/tile_000_000/run/models/1/{TILE_SPLAT}.splat").unlink()

        result, root = self.run_grid("images", self.merge_config(), "--merge-only", prepare=prepare)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Splat absent pour le modèle 1",
                      (root / "output/grid/work/tile_000_000/tile.log").read_text())
        self.assertFalse((root / "training_called").exists())

    def test_slurm_single_tile_submits_one_task_with_its_identifier(self):
        def prepare(root):
            (root / "images").mkdir()
            sbatch = root / "sbatch"
            sbatch.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{root / "submitted"}"\necho 123\n')
            sbatch.chmod(0o755)

        result, root = self.run_grid(
            "images", self.merge_config()
            + 'SLURM_PARTITION=test\nPATH="$(dirname -- "${BASH_SOURCE[0]}"):$PATH"\n',
            "--merge-only", "--slurm", "--tile", "tile_000_000", prepare=prepare,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        submitted = (root / "submitted").read_text()
        self.assertIn("--array=0-0%1", submitted)
        self.assertIn("--tile tile_000_000", submitted)
        self.assertNotIn("SLURM_ARRAY_TASK_ID", submitted)

    def test_slurm_repeated_tile_submits_one_task_per_requested_tile(self):
        def prepare(root):
            (root / "images").mkdir()
            sbatch = root / "sbatch"
            sbatch.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{root / "submitted"}"\necho 123\n')
            sbatch.chmod(0o755)

        result, root = self.run_grid(
            "images", self.merge_config()
            + 'GRID_BBOX="651000,6861000,651200,6861100"\n'
            + 'SLURM_PARTITION=test\nPATH="$(dirname -- "${BASH_SOURCE[0]}"):$PATH"\n',
            "--merge-only", "--slurm", "--tile", "tile_000_000", "--tile", "tile_000_001", prepare=prepare,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        submitted = (root / "submitted").read_text()
        self.assertIn("--array=0-1%", submitted)
        self.assertIn("tile_000_000", submitted)
        self.assertIn("tile_000_001", submitted)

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
        self.assertIn('--tile "$(python3 ', submitted)
        self.assertIn('sed -n "$((SLURM_ARRAY_TASK_ID + 1))p"', submitted)
        self.assertNotIn("grid-prep", submitted)

    def test_merge_only_preserves_rejection_of_different_model_frames(self):
        result, root = self.run_grid(
            "images", self.merge_config(), "--merge-only",
            prepare=lambda root: self.prepare_model_splats(root, different_gauges=True),
        )
        self.assertNotEqual(result.returncode, 0)
        log = (root / "output/grid/work/tile_000_000/tile.log").read_text()
        self.assertIn("repères différents", log)
        self.assertFalse((root / f"output/grid/splats/{TILE_SPLAT}.splat").exists())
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
                        f'GRID_BBOX="651000,6861000,651100,6861100"\nBBOX={value}\n',
                        *options,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("BBOX", result.stderr)
                    self.assertIn("GRID_BBOX", result.stderr)
                    self.assertFalse((root / "output").exists())

    def test_images_grid_rejects_all_panoramax_parameters_before_work(self):
        for assignment in ('BBOX=""', 'BBOX="651000,6861000,651100,6861100"',
                           'PANORAMAX_CUSTOM_SETTING="value"'):
            for options in (("--plan-only",), ("--slurm",), ()):
                with self.subTest(assignment=assignment, options=options):
                    result, root = self.run_grid(
                        "images", f'GRID_BBOX="651000,6861000,651100,6861100"\n{assignment}\n',
                        *options,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(assignment.split("=")[0], result.stderr)
                    self.assertFalse((root / "output").exists())

    def test_images_grid_accepts_shared_bbox_crs(self):
        result, root = self.run_grid(
            "images",
            'GRID_BBOX="450000,5400000,450100,5400100"\nGEOREF_CRS=32631\n'
            'SFM_IMAGES_DIR="$(dirname -- "${BASH_SOURCE[0]}")/images"\n',
            "--plan-only", prepare=lambda path: (path / "images").mkdir(),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        manifest = json.loads((root / "output/grid/manifest.json").read_text())
        self.assertEqual(manifest["epsg"], 32631)

    def test_old_grid_crs_is_rejected(self):
        result, root = self.run_grid(
            "panoramax",
            'GRID_BBOX="651000,6861000,651100,6861100"\nGRID_CRS=2154\n',
            "--plan-only",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("utiliser GEOREF_CRS", result.stderr)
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
        tiles = json.loads((root / "output/grid/tiles.geojson").read_text())
        self.assertEqual(tiles["crs"]["properties"]["name"], "urn:ogc:def:crs:EPSG::4326")
        self.assertEqual(tiles["features"][0]["properties"]["epsg_native"], 2154)
        native = json.loads((root / "output/grid/tiles_grid_crs.geojson").read_text())
        self.assertEqual(native["crs"]["properties"]["name"], "urn:ogc:def:crs:EPSG::2154")
        self.assertEqual(native["features"][0]["geometry"]["coordinates"][0][0], [651000.0, 6861000.0])
        self.assertEqual(native["features"][0]["properties"], tiles["features"][0]["properties"])

    def test_grid_native_geojson_uses_configured_crs(self):
        result, root = self.run_grid(
            "panoramax",
            'GEOREF_CRS="epsg:32631"\nGRID_BBOX="450000,5400000,450100,5400100"\n',
            "--plan-only",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        native = json.loads((root / "output/grid/tiles_grid_crs.geojson").read_text())
        self.assertEqual(native["crs"]["properties"]["name"], "urn:ogc:def:crs:EPSG::32631")
        self.assertEqual(native["features"][0]["geometry"]["coordinates"][0][0], [450000.0, 5400000.0])
        self.assertEqual(native["features"][0]["properties"]["epsg_native"], 32631)

    def test_panoramax_tile_uses_grid_crs_for_download_bbox(self):
        result, root = self.run_grid(
            "panoramax",
            'GEOREF_CRS=32631\nGRID_BBOX="450000,5400000,450100,5400100"\n'
            'PANORAMAX_QUALITY=invalid\n',
            "--tile", "tile_000_000",
        )
        self.assertNotEqual(result.returncode, 0)
        tile = root / "output/grid/work/tile_000_000"
        self.assertIn("PANORAMAX_QUALITY", (tile / "tile.log").read_text())
        config = (tile / "tile.conf").read_text()
        self.assertIn('BBOX="450000.0,5400000.0,450100.0,5400100.0"', config)
        self.assertIn('GEOREF_CRS="EPSG:32631"', config)


if __name__ == "__main__":
    unittest.main()
