import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/libs/python"))
from pipeline_report import Reporter, merge_grid_reports, update


class PipelineReportTests(unittest.TestCase):
    def test_grid_merges_models_and_archives_without_duplicates_or_lost_history(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tile = root / "tile_000_000"
            run = tile / "run"
            model = run / "models/1"
            parent_id = update(run, "start", name="parent")
            model_id = update(model, "start", name="model", parent=parent_id)
            update(model, "phase", run_id=model_id, phase="training")
            update(model, "finish", run_id=model_id)
            update(run, "finish", run_id=parent_id)
            output = root / "tile_000_000.pipeline_report.json"
            self.assertTrue(merge_grid_reports(tile, output))
            report = json.loads(output.read_text())
            self.assertEqual(report["tile"], "tile_000_000")
            self.assertEqual(len(report["runs"]), 2)
            by_id = {entry["id"]: entry for entry in report["runs"]}
            self.assertEqual(by_id[model_id]["parent_id"], parent_id)
            self.assertEqual(by_id[model_id]["source_workspace"], "run/models/1")
            self.assertEqual(by_id[model_id]["phases"][0]["name"], "training")
            self.assertEqual(by_id[parent_id]["source_workspace"], "run")
            self.assertIsNotNone(report["finished_at"])

            archive = tile / "logs/artifacts/run"
            archive.parent.mkdir(parents=True)
            run.rename(archive)
            self.assertTrue(merge_grid_reports(tile, output, allow_missing=True))
            self.assertEqual(len(json.loads(output.read_text())["runs"]), 2)

            new_id = update(tile / "run", "start", name="redo")
            update(tile / "run", "finish", run_id=new_id)
            self.assertTrue(merge_grid_reports(tile, output))
            ids = {entry["id"] for entry in json.loads(output.read_text())["runs"]}
            self.assertEqual(ids, {parent_id, model_id, new_id})

    def test_grid_missing_and_invalid_reports_do_not_replace_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tile = root / "tile"
            output = root / "report.json"
            self.assertFalse(merge_grid_reports(tile, output, allow_missing=True))
            self.assertFalse(output.exists())
            with self.assertRaisesRegex(ValueError, "Aucun rapport"):
                merge_grid_reports(tile, output)
            update(tile / "run", "start", name="parent")
            self.assertTrue(merge_grid_reports(tile, output))
            before = output.read_text()
            bad = tile / "run/models/2/pipeline_report.json"
            bad.parent.mkdir(parents=True)
            bad.write_text("{invalid")
            with self.assertRaises(ValueError):
                merge_grid_reports(tile, output)
            self.assertEqual(output.read_text(), before)

    def test_training_convergence_metrics_are_reported_per_block(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            block = workspace / "logs/artifacts/gs/block_000"
            block.mkdir(parents=True)
            (block / "train.log").write_text(
                "étape    100/20000 (  0 %)  splats 10  rgb_loss=0.5  ssim=0.1\n"
                "étape  19201/20000 ( 96 %)  splats 4000000  [écoulé 01:56:14.781 | reste 00:04:37.604]  rgb_loss=0.02756  ssim=0.9393  psnr=26.79  pca_lambda1=0.0066  "
                "pca_tangent=0.3633  pca_normal=0.09317  num_added=0\nEntraînement terminé\n")
            run_id = update(workspace, "start", name="test")
            update(workspace, "finish", run_id=run_id)
            training = json.loads((workspace / "pipeline_report.json").read_text())["runs"][0]["statistics"]["training"]
            self.assertEqual(training["block_000"], {
                "rgb_loss": 0.02756, "ssim": 0.9393, "psnr": 26.79, "pca_lambda1": 0.0066,
                "pca_tangent": 0.3633, "pca_normal": 0.09317, "num_added": 0.0, "splats": 4000000, "iterations": 19201,
                "total_iterations": 20000})

    def test_unreadable_training_log_is_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            block = workspace / "gs/block_000"
            block.mkdir(parents=True)
            (block / "train.log").write_bytes(b"\xff\xfe rgb_loss=1e999 \x00")
            (workspace / "gs/block_001").mkdir()
            run_id = update(workspace, "start", name="test")
            update(workspace, "finish", run_id=run_id)
            statistics = json.loads((workspace / "pipeline_report.json").read_text())["runs"][0]["statistics"]
            self.assertNotIn("training", statistics)

    def test_interrupted_partition_manifest_is_reported_without_blocking_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "blocks").mkdir()
            (root / "blocks/manifest.json").write_text('{"blocks":')
            run = update(root, "start", name="resume")
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                update(root, "finish", run_id=run, code=1)
            data = json.loads((root / "pipeline_report.json").read_text())["runs"][0]
            self.assertEqual(data["status"], "failed")
            self.assertNotIn("blocks", data["statistics"])
            self.assertIn("incomplet", data["statistics"]["artifact_errors"][0])
            self.assertIn("AVERTISSEMENT", errors.getvalue())

    def test_dates_durations_failure_and_statistics(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/"inputs.json").write_text(json.dumps({"images": [1, 2, 3]}))
            (root/"scene.splat").write_bytes(bytes(64))
            with patch("pipeline_report.time.time", side_effect=[100., 101., 104., 109.]):
                run = update(root, "start", name="test")
                update(root, "phase", run_id=run, phase="prepare")
                update(root, "phase", run_id=run, phase="train")
                update(root, "finish", run_id=run, code=7)
            report = json.loads((root/"pipeline_report.json").read_text())
            data = report["runs"][0]
            self.assertEqual(data["duration_seconds"], 9)
            self.assertEqual(data["phases"][0]["duration_seconds"], 3)
            self.assertEqual(data["phases"][1]["duration_seconds"], 5)
            self.assertEqual(data["phases"][1]["status"], "failed")
            self.assertEqual(data["exit_code"], 7)
            self.assertIn("+00:00", data["started_at"])
            self.assertEqual(data["statistics"]["selected_images"], 3)
            self.assertEqual(data["statistics"]["splats"]["scene.splat"]["count"], 2)

    def test_concurrent_jobs_do_not_overwrite_each_other(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(__file__).resolve().parents[3] / "tools/libs/python/pipeline_report.py"
            jobs = [subprocess.Popen([sys.executable, str(script), "start",
                                      "--workspace", directory, "--name", f"job{i}"],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    for i in range(8)]
            ids = []
            for job in jobs:
                stdout, stderr = job.communicate(timeout=20)
                self.assertEqual(job.returncode, 0, stderr)
                ids.append(stdout.strip())
            self.assertEqual(len(set(ids)), 8)
            report = json.loads((Path(directory)/"pipeline_report.json").read_text())
            self.assertEqual(len(report["runs"]), 8)
            for run in ids:
                update(directory, "finish", run_id=run)
            report = json.loads((Path(directory)/"pipeline_report.json").read_text())
            self.assertIsNotNone(report["finished_at"])

    def test_context_records_exception_and_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict("os.environ", {"PIPELINE_REPORT_PARENT_ID": "parent"}):
                with self.assertRaisesRegex(ValueError, "failed"):
                    with Reporter(directory, "test") as report:
                        report.phase("extraction")
                        raise ValueError("failed")
            data = json.loads((Path(directory)/"pipeline_report.json").read_text())["runs"][0]
            self.assertEqual(data["parent_id"], "parent")
            self.assertEqual(data["status"], "failed")
            self.assertEqual(data["statistics"]["error"], "failed")


if __name__ == "__main__":
    unittest.main()
