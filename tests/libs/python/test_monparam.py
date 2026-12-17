import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "scripts/helper.sh"


class HelperTest(unittest.TestCase):
    def test_image_mask_is_listed_in_mask_phase(self):
        result = subprocess.run(
            ["bash", str(HELPER), "--phase", "masques"],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("MASKS_IMAGE", result.stdout)

    def test_bbox_documented_without_default_is_listed(self):
        result = subprocess.run(
            ["bash", str(HELPER), "BBOX"], text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("non définie", result.stdout)
        self.assertNotIn("usr/bin/env", result.stdout)

    def test_direct_helper_loads_defaults_outside_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                ["bash", str(HELPER), "SFM_METHOD", "HLOC_CAMERA_MODEL"],
                cwd=directory, text=True, capture_output=True,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SFM_METHOD", result.stdout)
        self.assertIn("HLOC_CAMERA_MODEL", result.stdout)
        self.assertIn("OPENCV", result.stdout)

    def test_sourced_helper_and_unknown_phase(self):
        result = subprocess.run(
            ["bash", "-c", 'source "$1"; monparam --phase slurm', "_", str(HELPER)],
            text=True, capture_output=True, env=os.environ.copy(),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("SLURM_PARTITION", result.stdout)
        result = subprocess.run(
            ["bash", str(HELPER), "--phase", "inconnue"],
            text=True, capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Phase inconnue", result.stdout)

    def test_unknown_param_suggests_only_related_names(self):
        result = subprocess.run(
            ["bash", str(HELPER), "MVS"], text=True, capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        suggested = [line.split()[0] for line in result.stdout.splitlines() if line.startswith("  ")]
        self.assertTrue(suggested)
        self.assertTrue(all("MVS" in key for key in suggested), suggested)

    def test_unknown_param_with_four_chars_lists_every_substring_match(self):
        result = subprocess.run(
            ["bash", str(HELPER), "CAMERA_"], text=True, capture_output=True,
        )
        suggested = [line.split()[0] for line in result.stdout.splitlines() if line.startswith("  ")]
        self.assertGreater(len(suggested), 5)
        self.assertEqual(suggested, sorted(suggested))
        self.assertTrue(all("CAMERA_" in key for key in suggested), suggested)


class ConditionAndInlineCommentTest(unittest.TestCase):
    def test_condition_is_separated_from_explanation(self):
        result = subprocess.run(
            ["bash", str(HELPER), "SFM_GROUND_OVERSHOOT_TOLERANCE_M"], text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Condition : SFM_GROUND_ENRICH=true", result.stdout)
        self.assertIn("Dépassement toléré", result.stdout)
        self.assertNotIn("Actif uniquement", result.stdout.split("Rôle et valeurs")[1])

    def test_inline_comment_is_read(self):
        result = subprocess.run(
            ["bash", str(HELPER), "TRAIN_MASKS_BACKEND"], text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("spirula|segmentation", result.stdout)
