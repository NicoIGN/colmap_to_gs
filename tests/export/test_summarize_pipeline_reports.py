import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "tools/export/summarize_pipeline_reports.py"


class SummarizePipelineReportsTest(unittest.TestCase):
    def test_old_mask_phase_is_labeled_as_including_reconstruction(self):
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
            self.assertIn("masques et reconstruction SfM", result.stdout)
            self.assertNotIn("masques SfM / entraînement", result.stdout)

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
