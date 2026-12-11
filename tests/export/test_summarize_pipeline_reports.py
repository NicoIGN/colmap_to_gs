import json
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "tools/export/summarize_pipeline_reports.py"
SPEC = importlib.util.spec_from_file_location("summarize_pipeline_reports", SCRIPT)
summary = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(summary)


class SummarizePipelineReportsTest(unittest.TestCase):
    def test_old_mask_phase_is_not_falsely_split(self):
        with tempfile.TemporaryDirectory() as temporary:
            report = Path(temporary) / "pipeline_report.json"
            report.write_text(json.dumps({"runs": [{
                "id": "run", "duration_seconds": 100, "status": "completed",
                "phases": [{"name": "masques SfM / entraînement", "duration_seconds": 90}],
            }]}))
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(report)],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("Non ventilé", result.stdout)
            self.assertIn("anciennes phases regroupant plusieurs étapes", result.stdout)
            self.assertRegex(result.stdout, r"Non ventilé\s+1\s+1m30s")
            self.assertNotIn("masques SfM / entraînement", result.stdout)

    def test_nested_runs_are_split_without_counting_parent_twice(self):
        runs = [
            {"id": "parent", "started_epoch": 0, "duration_seconds": 160, "phases": [
                {"name": "production COLMAP", "started_epoch": 0, "duration_seconds": 100},
                {"name": "géoréférencement", "started_epoch": 100, "duration_seconds": 10},
                {"name": "entraînement block_000", "started_epoch": 110, "duration_seconds": 30},
                {"name": "fusion des splats des blocs", "started_epoch": 140, "duration_seconds": 20},
            ]},
            {"id": "child", "parent_id": "parent", "started_epoch": 10, "duration_seconds": 90, "phases": [
                {"name": "sélection des images", "started_epoch": 10, "duration_seconds": 10},
                {"name": "génération des masques SfM / entraînement", "started_epoch": 20, "duration_seconds": 20},
                {"name": "reconstruction SfM", "started_epoch": 40, "duration_seconds": 60},
            ]},
        ]
        stages, missing = summary.summarize_stages(runs)
        self.assertFalse(missing)
        self.assertEqual([stages[name][0] for name in summary.STAGES], [20, 20, 70, 30, 20, 0])
        self.assertEqual(sum(seconds for seconds, _ in stages.values()), 160)

    def test_children_outside_parent_and_missing_timestamps(self):
        runs = [
            {"id": "parent", "duration_seconds": 10, "phases": [
                {"name": "soumission Slurm : prepare", "started_epoch": 0, "duration_seconds": 10},
            ]},
            {"id": "child", "parent_id": "parent", "started_epoch": 20, "duration_seconds": 30,
             "phases": [{"name": "reconstruction SfM", "started_epoch": 20, "duration_seconds": 30}]},
        ]
        stages, missing = summary.summarize_stages(runs)
        self.assertFalse(missing)
        self.assertEqual(stages["Prétraitement"][0], 10)
        self.assertEqual(stages["SfM"][0], 30)
        del runs[1]["started_epoch"]
        _, missing = summary.summarize_stages(runs)
        self.assertTrue(missing)

    def test_mixed_legacy_panoramax_phase_is_not_classified_as_sfm(self):
        self.assertEqual(
            summary.stage_category("reconstruction SfM, découpage COLMAP et entraînement des blocs"),
            "Non ventilé",
        )

    def test_old_unmasked_colmap_run_includes_sfm_in_image_selection(self):
        run = {"id": "run", "pipeline": "images_to_colmap", "duration_seconds": 100,
               "phases": [{"name": "sélection des images", "duration_seconds": 100}]}
        stages, _ = summary.summarize_stages([run])
        self.assertEqual(stages["Non ventilé"][0], 100)
        self.assertEqual(stages["Prétraitement"][0], 0)

    def test_overlapping_children_are_subtracted_once(self):
        parent = {"id": "parent", "duration_seconds": 100, "phases": [
            {"name": "production COLMAP", "started_epoch": 0, "duration_seconds": 100}]}
        children = [
            {"id": str(start), "parent_id": "parent", "started_epoch": start,
             "duration_seconds": 50, "phases": []}
            for start in (10, 30)
        ]
        stages, _ = summary.summarize_stages([parent, *children])
        self.assertEqual(stages["SfM"][0], 30)

    def test_num_images_fallback_and_image_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = root / "pipeline_report.json"
            report.write_text(json.dumps({"runs": [{
                "id": "run", "duration_seconds": 100, "status": "completed", "phases": [],
            }]}))
            images = root / "images"
            images.mkdir()
            (images / "image.jpg").write_bytes(b"image")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(report), "--num-images", "10",
                 "--image-dir", str(images)],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("Images : 10", result.stdout)
            self.assertIn("Temps moyen par image : 0m10s", result.stdout)
            self.assertIn("Entrées (1 fichiers)", result.stdout)

            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(report)],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("inconnu (utiliser --num-images)", result.stdout)


if __name__ == "__main__":
    unittest.main()
