import os
from pathlib import Path
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]


class GridConfigTest(unittest.TestCase):
    def run_grid(self, source, extra, *options):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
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
