import json
from pathlib import Path
import tempfile
import unittest

from tools.libs.python.pipeline_cleanup import cleanup


class PipelineCleanupTest(unittest.TestCase):
    def fixture(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        workspace = root / "output"
        workspace.mkdir()
        final = workspace / "scene.splat"
        final.write_bytes(bytes(64))
        final.with_suffix(".metadata.json").write_text('{"output_reference": {}}')
        return root, workspace, final

    def test_removes_intermediates_but_preserves_final_inputs_and_all_logs(self):
        root, workspace, final = self.fixture()
        source = root / "source"
        source.mkdir()
        (source / "input.jpg").write_bytes(b"image")
        shared = root / "shared_masks"
        shared.mkdir()
        (shared / "mask.png").write_bytes(b"mask")
        block = workspace / "gs/block_000"
        block.mkdir(parents=True)
        (block / "checkpoint.ply").write_bytes(b"checkpoint")
        (block / "train.log").write_text("training completed")
        (block / "images").symlink_to(source, target_is_directory=True)
        (workspace / "train_masks").symlink_to(shared, target_is_directory=True)
        (workspace / "images").symlink_to(source, target_is_directory=True)
        (workspace / "sfm").mkdir()
        (workspace / "sfm/sparse.bin").write_bytes(b"model")
        (workspace / "sparse_clean").mkdir()
        (workspace / "sparse_clean/density_report.json").write_text('{"bbox_clean": {}}')
        (workspace / "sparse_rejected").mkdir()
        (workspace / "sparse_rejected/points3D.bin").write_bytes(b"rejected")
        (workspace / "sparse_ground").mkdir()
        (workspace / "sparse_ground/points3D.bin").write_bytes(b"ground")
        (workspace / "logs").mkdir()
        (workspace / "logs/pipeline.out").write_text("completed")
        (workspace / "panoramax").mkdir()
        (workspace / "panoramax/input.jpg").write_bytes(b"download")
        (workspace / "lidar").mkdir()
        (workspace / "lidar/lidar.laz").write_bytes(b"shared cache")
        cleanup(workspace, final, environ={"SFM_IMAGES_DIR": str(source), "TRAIN_MASKS_DIR": str(shared)})
        self.assertTrue(final.is_file())
        self.assertTrue(final.with_suffix(".metadata.json").is_file())
        self.assertFalse((workspace / "gs").exists())
        self.assertFalse((workspace / "sparse_rejected").exists())
        self.assertFalse((workspace / "sparse_ground").exists())
        self.assertFalse((workspace / "sfm").exists())
        self.assertEqual((workspace / "logs/artifacts/gs/block_000/train.log").read_text(), "training completed")
        self.assertEqual((workspace / "logs/artifacts/sparse_clean/density_report.json").read_text(),
                         '{"bbox_clean": {}}')
        self.assertEqual((source / "input.jpg").read_bytes(), b"image")
        self.assertEqual((shared / "mask.png").read_bytes(), b"mask")
        self.assertTrue((workspace / "panoramax/input.jpg").is_file())
        self.assertTrue((workspace / "lidar/lidar.laz").is_file())

    def test_shared_inputs_inside_an_artifact_directory_are_preserved(self):
        _, workspace, final = self.fixture()
        shared = workspace / "models/shared_masks"
        shared.mkdir(parents=True)
        (shared / "mask.png").write_bytes(b"original")
        (workspace / "models/temporary.ply").write_bytes(b"temporary")
        cleanup(workspace, final, environ={"SFM_MASKS_DIR": str(shared)})
        self.assertEqual((shared / "mask.png").read_bytes(), b"original")
        self.assertFalse((workspace / "models/temporary.ply").exists())

    def test_image_mask_inside_artifact_directory_is_preserved(self):
        _, workspace, final = self.fixture()
        (workspace / "images").mkdir()
        fixed = workspace / "images/fixed.png"
        fixed.write_bytes(b"mask")
        (workspace / "images/generated.jpg").write_bytes(b"temporary")
        cleanup(workspace, final, environ={"IMAGE_MASK": str(fixed)})
        self.assertEqual(fixed.read_bytes(), b"mask")
        self.assertFalse((workspace / "images/generated.jpg").exists())

    def test_non_grid_run_directory_is_not_a_generated_artifact(self):
        _, workspace, final = self.fixture()
        unrelated = workspace / "run"
        unrelated.mkdir()
        (unrelated / "input.bin").write_bytes(b"input")
        cleanup(workspace, final, environ={})
        self.assertEqual((unrelated / "input.bin").read_bytes(), b"input")

    def test_cleanup_waits_for_final_metadata_and_rejects_symlinked_workspace(self):
        root, workspace, final = self.fixture()
        artifacts = workspace / "blocks"
        artifacts.mkdir()
        (artifacts / "model.bin").write_bytes(b"model")
        final.with_suffix(".metadata.json").unlink()
        with self.assertRaisesRegex(ValueError, "métadonnées absents"):
            cleanup(workspace, final, environ={})
        self.assertTrue((artifacts / "model.bin").is_file())
        final.with_suffix(".metadata.json").write_text("{}")
        alias = root / "alias"
        alias.symlink_to(workspace, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "Workspace interdit"):
            cleanup(alias, final, environ={})
        self.assertTrue((artifacts / "model.bin").is_file())

    def test_grid_cleanup_preserves_external_final_and_archives_nested_logs(self):
        _, workspace, final = self.fixture()
        tile = workspace / "work/tile"
        model = tile / "run/models/0"
        (model / "logs").mkdir(parents=True)
        (model / "logs/all.out").write_text("model complete")
        (model / "scene.splat").write_bytes(b"intermediate")
        (tile / "tile.log").write_text("tile complete")
        cleanup(tile, final, environ={}, grid_tile=True)
        self.assertFalse((tile / "run").exists())
        self.assertTrue(final.is_file())
        self.assertEqual((tile / "tile.log").read_text(), "tile complete")
        self.assertEqual((tile / "logs/artifacts/run/models/0/logs/all.out").read_text(), "model complete")

    def test_grid_tile_is_cleaned_when_input_directory_contains_the_grid_output(self):
        root, workspace, final = self.fixture()
        tile = workspace / "work/tile"
        (tile / "run/sfm").mkdir(parents=True)
        (tile / "run/sfm/sparse.bin").write_bytes(b"model")
        (tile / "images").mkdir()
        (tile / "images/frame.jpg").write_bytes(b"image")
        cleanup(tile, final, protected=[root], environ={}, grid_tile=True)
        self.assertFalse((tile / "run").exists())
        self.assertFalse((tile / "images").exists())
        self.assertTrue(final.is_file())

    def test_splat_named_georef_folder_is_cleaned_and_sidecar_kept(self):
        _, workspace, final = self.fixture()
        georef = workspace / f"{final.stem}.georef"
        (georef / "sparse").mkdir(parents=True)
        (georef / "sparse/points3D.bin").write_bytes(b"sparse")
        final.with_name(f"{final.stem}.georef.json").write_text("{}")
        cleanup(workspace, final, environ={})
        self.assertFalse(georef.exists())
        self.assertTrue(final.with_name(f"{final.stem}.georef.json").is_file())

    def test_repeated_cleanup_does_not_overwrite_previous_logs(self):
        _, workspace, final = self.fixture()
        for text in ("first run", "second run"):
            block = workspace / "gs/block"
            block.mkdir(parents=True)
            (block / "train.log").write_text(text)
            cleanup(workspace, final, environ={})
        archived = [path.read_text() for path in (workspace / "logs").rglob("train.log")]
        self.assertCountEqual(archived, ["first run", "second run"])

    def test_symlinked_log_directory_is_rejected_before_deleting_artifacts(self):
        root, workspace, final = self.fixture()
        shared = root / "shared_logs"
        shared.mkdir()
        (workspace / "logs").symlink_to(shared, target_is_directory=True)
        (workspace / "sfm").mkdir()
        (workspace / "sfm/model.bin").write_bytes(b"model")
        with self.assertRaisesRegex(ValueError, "logs"):
            cleanup(workspace, final, environ={})
        self.assertTrue((workspace / "sfm/model.bin").is_file())
        self.assertEqual(list(shared.iterdir()), [])

    def test_symlinked_cleanup_report_does_not_overwrite_shared_file(self):
        root, workspace, final = self.fixture()
        shared = root / "shared.json"
        shared.write_text("shared")
        (workspace / "logs").mkdir()
        (workspace / "logs/cleanup.json").symlink_to(shared)
        (workspace / "sfm").mkdir()
        with self.assertRaisesRegex(ValueError, "rapport"):
            cleanup(workspace, final, environ={})
        self.assertTrue((workspace / "sfm").is_dir())
        self.assertEqual(shared.read_text(), "shared")


if __name__ == "__main__":
    unittest.main()
