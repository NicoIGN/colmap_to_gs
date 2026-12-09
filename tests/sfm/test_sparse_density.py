import os
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
HELPER = REPO_ROOT / "tools/sfm/sparse_density.sh"

FAKE_PYTHON = textwrap.dedent("""\
    #!/usr/bin/env bash
    echo "$@" >> "$CALL_LOG"
    case "$1" in
      *filter_sparse_density.py)
        [[ "$2" == --version ]] && { echo 2; exit 0; }
        output=""
        while (($#)); do
          [[ "$1" == --output ]] && output="$2"
          shift
        done
        mkdir -p "${output}_clean"
        echo '{}' > "${output}_clean/density_report.json"
        ;;
    esac
    """)


class SparseDensityStageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.python = self.tmp / "python"
        self.python.write_text(FAKE_PYTHON, encoding="utf-8")
        self.python.chmod(self.python.stat().st_mode | stat.S_IEXEC)
        self.log = self.tmp / "calls.log"
        self.sparse = self.tmp / "sparse"
        self.guard = self.tmp / "blocks"

    def run_stage(self, vote="0.75", guard_exists=False):
        if guard_exists:
            self.guard.mkdir(exist_ok=True)
            (self.guard / "manifest.json").write_text("{}", encoding="utf-8")
        script = (
            f'source "{HELPER}"; '
            'die() { echo "$*" >&2; exit 1; }; '
            'sparse_density_stage "$IN" "$OUT" "$GUARD"'
        )
        env = {
            **os.environ,
            "repo_root": str(REPO_ROOT),
            "PYTHON_BIN": str(self.python),
            "NUM_CPUS": "2",
            "SFM_DENSITY_VOTE_FRACTION": vote,
            "SFM_DENSITY_FAR_SUPPORT_RATE": "0.25",
            "SFM_DENSITY_Z_LOW_QUANTILE": "0.0005",
            "SFM_DENSITY_Z_HIGH_QUANTILE": "0.9995",
            "SFM_DENSITY_PLANAR_QUANTILE": "0.995",
            "SFM_DENSITY_MIN_VIEWS": "2",
            "CALL_LOG": str(self.log),
            "IN": str(self.tmp / "in"),
            "OUT": str(self.sparse),
            "GUARD": str(self.guard),
        }
        return subprocess.run(["bash", "-c", script], env=env,
                              capture_output=True, text=True)

    def filter_calls(self):
        lines = self.log.read_text(encoding="utf-8").splitlines()
        return [line for line in lines if "filter_sparse_density.py --input" in line]

    def test_second_run_with_same_settings_reuses_cache(self):
        self.assertEqual(self.run_stage().returncode, 0)
        self.assertEqual(self.run_stage().returncode, 0)
        self.assertEqual(len(self.filter_calls()), 1)
        self.assertTrue((self.tmp / "sparse_clean/.density_done").is_file())

    def test_changed_settings_refused_when_outputs_exist(self):
        self.assertEqual(self.run_stage().returncode, 0)
        result = self.run_stage(vote="0.5", guard_exists=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Réglages ou version du filtre de densité modifiés", result.stderr)
        self.assertEqual(len(self.filter_calls()), 1)


if __name__ == "__main__":
    unittest.main()


class BlocksSplitSourceTest(unittest.TestCase):
    def run_check(self, blocks, gs, source):
        script = f'die() {{ echo "$*" >&2; exit 1; }}; source "{HELPER}"; blocks_check_split_source "$1" "$2" "$3"'
        return subprocess.run(["bash", "-c", script, "bash", str(blocks), str(gs), source],
                              text=True, capture_output=True)

    def make_blocks(self, root, recorded):
        blocks = root / "blocks"
        blocks.mkdir()
        (blocks / "manifest.json").write_text("{}")
        (blocks / ".split_source").write_text(recorded + "\n")
        return blocks

    def test_stale_blocks_without_training_are_archived_and_resplit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blocks = self.make_blocks(root, "/x/sparse")
            gs = root / "gs"
            gs.mkdir()
            result = self.run_check(blocks, gs, "/x/sparse_ground")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(blocks.exists())
            self.assertTrue(any(root.glob("blocks.replaced-*/manifest.json")))

    def test_stale_blocks_with_training_outputs_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blocks = self.make_blocks(root, "/x/sparse")
            gs = root / "gs"
            (gs / "block_000").mkdir(parents=True)
            result = self.run_check(blocks, gs, "/x/sparse_ground")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("choisir un nouvel OUTPUT_DIR", result.stderr)
            self.assertTrue(blocks.is_dir())

    def test_matching_source_is_kept(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blocks = self.make_blocks(root, "/x/sparse_ground")
            result = self.run_check(blocks, root / "gs", "/x/sparse_ground")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((blocks / "manifest.json").is_file())
