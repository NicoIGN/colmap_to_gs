import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "local" / "panoramax_to_3dgs.sh"


def write_harness(root, extra_config="", selection=None):
    """Faux python3 et faux bash (qui intercepte images_to_3dgs.sh) ; renvoie (output, config, log, execute)."""
    output = root / "output"
    selection = {"selected": 1, "focal_px": 1234.5, "camera_model": None} if selection is None else selection
    tools = root / "bin"
    tools.mkdir()
    fake_python = tools / "python3"
    fake_python.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "args = sys.argv[1:]\n"
        "if args and args[0] not in ('-', '-c') and not args[0].endswith(('pipeline_report.py', 'pipeline_lock.py')):\n"
        "  with open(os.environ['COMMAND_LOG'], 'a') as log:\n"
        "    log.write(os.path.basename(args[0]) + ' ' + ' '.join(args[1:]) + '\\n')\n"
        "if args and args[0].endswith('download.py'):\n"
        "  root = args[args.index('--output-dir') + 1]\n"
        "  bbox = [float(x) for x in args[args.index('--bbox') + 1].split(',')]\n"
        "  os.makedirs(os.path.join(root, 'images'), exist_ok=True)\n"
        "  os.makedirs(os.path.join(root, 'metadata'), exist_ok=True)\n"
        "  json.dump({'bbox':bbox,'api_url':args[args.index('--api-url')+1],"
        "    'datetime':None,'quality':args[args.index('--quality')+1],"
        "    'image_max':int(args[args.index('--image-max')+1]),"
        "    'bbox_epsg':int(args[args.index('--crs')+1].split(':')[1])},"
        "    open(os.path.join(root,'request.json'),'w'))\n"
        "  json.dump({'available':1,'selected':1}, open(os.path.join(root,'summary.json'),'w'))\n"
        "  open(os.path.join(root,'images','photo.jpg'),'wb').write(b'jpeg')\n"
        "  json.dump({'download':{}}, open(os.path.join(root,'metadata','photo.json'),'w'))\n"
        "  json.dump({'image':'images/photo.jpg','status':'downloaded'},"
        "    open(os.path.join(root,'manifest.jsonl'),'w'))\n"
        "elif args and args[0].endswith('prepare_panoramax.py'):\n"
        "  out=args[args.index('--output-dir')+1]; imgs=args[args.index('--images-dir')+1]\n"
        "  os.makedirs(imgs,exist_ok=True); open(os.path.join(imgs,'photo.jpg'),'wb').write(b'jpeg')\n"
        f"  json.dump({selection!r},open(os.path.join(out,'selection.json'),'w'))\n"
        "elif args and args[0].endswith('gps_positions_file.py'):\n"
        "  open(args[args.index('--output')+1],'w').write('photo.jpg 0 0 0\\n')\n"
        "else:\n"
        "  os.execv(sys.executable,[sys.executable,*args])\n"
    )
    fake_python.chmod(0o755)
    real_bash = shutil.which("bash")
    fake_bash = tools / "bash"
    fake_bash.write_text(
        f"#!{real_bash}\n"
        'if [[ "${1:-}" == */images_to_3dgs.sh ]]; then\n'
        '  printf "images_to_3dgs %s\\n" "${*:2}" >> "$COMMAND_LOG"\n'
        '  cp "$2" "$(dirname "$COMMAND_LOG")/images_config.sh"\n'
        '  exit "${CHILD_STATUS:-0}"\n'
        "fi\n"
        'exec "' + real_bash + '" "$@"\n'
    )
    fake_bash.chmod(0o755)
    config = root / "dataset.sh"
    config.write_text(
        f'OUTPUT_DIR="{output}"\n'
        'BBOX="651000,6861000,652000,6862000"\n'
        'GEOREF_CRS="4326"\n'
        'PANORAMAX_API_URL="https://example.test/api"\n'
        'PANORAMAX_IMAGE_MAX="5"\n'
        f'PYTHON_BIN="{fake_python}"\n'
        'SPLIT_NUM_BLOCKS="2"\nTRAIN_NUM_ITER="3"\nTRAIN_SP_CAP_MAX="1000"\nTRAIN_SP_PRESET="3dgs"\n'
        'EXPORT_SPLAT_NAME="test.splat"\n'
        + extra_config
    )
    log = root / "commands.log"

    def execute(*phase, **env):
        return subprocess.run(
            ["bash", str(SCRIPT), str(config), *phase], cwd=root,
            env=dict(os.environ, PATH=f"{tools}:{os.environ['PATH']}", COMMAND_LOG=str(log), **env),
            capture_output=True, text=True, timeout=60,
        )

    return output, config, log, execute


class PanoramaxPipelineTest(unittest.TestCase):
    def test_existing_lambert93_request_uses_default_epsg(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dataset = root / "output" / "panoramax"
            (dataset / "images").mkdir(parents=True)
            (dataset / "images" / "photo.jpg").write_bytes(b"old")
            (dataset / "request.json").write_text(json.dumps({
                "bbox": [651000, 6861000, 652000, 6862000],
                "crs": "EPSG:2154",
                "api_url": "https://explore.panoramax.fr/api",
                "datetime": None, "quality": "hd", "image_max": None,
            }))
            python = root / "python3"
            python.write_text(
                f"#!{sys.executable}\n"
                "import os, sys\n"
                "if sys.argv[1:2] == ['-'] or sys.argv[1].endswith(('pipeline_report.py', 'pipeline_lock.py')):\n"
                f"  os.execv({sys.executable!r}, [{sys.executable!r}, *sys.argv[1:]])\n"
                "sys.exit(42)\n"
            )
            python.chmod(0o755)
            config = root / "config.sh"
            config.write_text(
                f'OUTPUT_DIR="{root / "output"}"\n'
                'BBOX="651000,6861000,652000,6862000"\n'
                'SPLIT_NUM_BLOCKS=2\nTRAIN_NUM_ITER=3\nTRAIN_SP_CAP_MAX=1000\nTRAIN_SP_PRESET=3dgs\n'
                f'PYTHON_BIN="{python}"\n'
            )
            result = subprocess.run(
                ["bash", str(SCRIPT), str(config), "prepare"],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 42, result.stderr)
            self.assertNotIn("PANORAMAX_REPLACE_REQUEST", result.stderr)
            self.assertNotIn("archivée", result.stdout)
            self.assertTrue((dataset / "images" / "photo.jpg").is_file())

    def test_download_fatal_error_names_stage_and_diagnostics(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            python = root / "failed-python"
            python.write_text(
                f"#!{sys.executable}\n"
                "import os, sys\n"
                "if sys.argv[1].endswith(('pipeline_report.py', 'pipeline_lock.py')):\n"
                "    os.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n"
                "sys.exit(13)\n")
            python.chmod(0o755)
            config = root / "config.sh"
            config.write_text(
                f'OUTPUT_DIR="{root / "output"}"\n'
                'BBOX="651000,6861000,652000,6862000"\n'
                'SPLIT_NUM_BLOCKS=2\nTRAIN_NUM_ITER=3\nTRAIN_SP_CAP_MAX=1000\nTRAIN_SP_PRESET=3dgs\n'
                f'PYTHON_BIN="{python}"\n'
            )
            result = subprocess.run(
                ["bash", str(SCRIPT), str(config)],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(result.returncode, 13)
            self.assertIn("téléchargement des photos Panoramax", result.stderr)
            self.assertIn("code 13", result.stderr)
            self.assertIn("summary.json", result.stderr)
            self.assertIn("manifest.jsonl", result.stderr)
            report = json.loads((root/"output/pipeline_report.json").read_text())["runs"][0]
            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["exit_code"], 13)
            self.assertEqual(report["phases"][-1]["name"], "téléchargement des photos Panoramax")

    def test_changed_request_stops_or_archives_previous_dataset(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            dataset = root / "output" / "panoramax"
            (dataset / "images").mkdir(parents=True)
            (dataset / "images" / "old.jpg").write_bytes(b"old")
            (dataset / "request.json").write_text(json.dumps({
                "bbox": [652600, 6863300, 652900, 6863500],
                "api_url": "https://explore.panoramax.fr/api", "datetime": None,
                "quality": "hd", "image_max": None,
            }))
            python = root / "python3"
            python.write_text(
                f"#!{sys.executable}\n"
                "import os, sys\n"
                "if sys.argv[1:2] == ['-'] or sys.argv[1].endswith(('pipeline_report.py', 'pipeline_lock.py')):\n"
                f"  os.execv({sys.executable!r}, [{sys.executable!r}, *sys.argv[1:]])\n"
                "sys.exit(42)\n"
            )
            python.chmod(0o755)
            config = root / "config.sh"
            config.write_text(
                f'OUTPUT_DIR="{root / "output"}"\n'
                'BBOX="652600,6863400,652800,6863500"\n'
                'SPLIT_NUM_BLOCKS=2\nTRAIN_NUM_ITER=3\nTRAIN_SP_CAP_MAX=1000\nTRAIN_SP_PRESET=3dgs\n'
                f'PYTHON_BIN="{python}"\n'
            )
            run = lambda: subprocess.run(["bash", str(SCRIPT), str(config), "prepare"],
                                         capture_output=True, text=True, timeout=15)
            result = run()
            self.assertEqual(result.returncode, 1)
            self.assertIn("PANORAMAX_REPLACE_REQUEST", result.stderr)
            self.assertIn("bbox", result.stderr)
            self.assertTrue((dataset / "images" / "old.jpg").is_file())
            with config.open("a") as stream:
                stream.write('PANORAMAX_REPLACE_REQUEST="true"\n')
            result = run()
            self.assertEqual(result.returncode, 42, result.stderr)
            self.assertIn("archivée", result.stdout)
            archives = list(dataset.parent.glob("panoramax.replaced-*"))
            self.assertEqual(len(archives), 1)
            self.assertTrue((archives[0] / "images" / "old.jpg").is_file())
            self.assertFalse((dataset / "images" / "old.jpg").exists())

    def test_phases_go_through_images_pipeline_with_derived_options(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output, _, log, execute = write_harness(root)
            selected = output / "panoramax_images"

            result = execute("prepare")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            commands = log.read_text().splitlines()
            self.assertEqual([c.split()[0] for c in commands],
                             ["download.py", "prepare_panoramax.py", "gps_positions_file.py", "images_to_3dgs"])
            self.assertIn(f"--images {selected} --phase prepare", commands[-1])
            config = (root / "images_config.sh").read_text()
            self.assertIn("unset BBOX ${!PANORAMAX_@}", config)
            self.assertIn(f"SFM_SP_POSITIONS={output / 'panoramax_positions.txt'}", config)
            self.assertIn("SFM_SP_FOCAL=1234.5", config)
            self.assertIn(f"SFM_SP_METADATA_DIR={output / 'panoramax/metadata'}", config)
            self.assertFalse((output / "test.panoramax").exists())

            log.write_text("")
            result = execute("train-block", "1", "--redo")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual([c.split()[0] for c in log.read_text().splitlines()], ["images_to_3dgs"])
            self.assertIn("--phase train-block --block 1 --redo", log.read_text())

            log.write_text("")
            result = execute("merge")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("--phase merge", log.read_text())
            provenance = output / "test.panoramax"
            self.assertTrue((provenance / "request.json").is_file())
            self.assertTrue((provenance / "manifest.jsonl").is_file())
            self.assertTrue((provenance / "metadata/photo.json").is_file())
            self.assertTrue((provenance / "selection.json").is_file())

    def test_360_selection_forces_equirectangular_without_focal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _, _, _, execute = write_harness(
                root, selection={"selected": 1, "focal_px": None, "camera_model": "equirectangular"})
            result = execute("prepare")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            config = (root / "images_config.sh").read_text()
            self.assertIn("SFM_CAMERA_MODEL=equirectangular", config)
            self.assertNotIn("SFM_SP_FOCAL", config)

    def test_user_positions_replace_stac_positions(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "mine.txt").write_text("photo.jpg 0 0 0\n")
            _, _, log, execute = write_harness(root, f'SFM_SP_POSITIONS="{root / "mine.txt"}"\n')
            result = execute("prepare")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("gps_positions_file.py", log.read_text())
            self.assertIn(f"SFM_SP_POSITIONS={root / 'mine.txt'}", (root / "images_config.sh").read_text())

    def test_failed_images_pipeline_status_is_propagated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output, _, _, execute = write_harness(root)
            result = execute("all", CHILD_STATUS="7")
            self.assertEqual(result.returncode, 7, result.stdout + result.stderr)
            self.assertFalse((output / "test.panoramax").exists())

    def test_generated_config_is_accepted_by_images_pipeline(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output, _, _, execute = write_harness(root, 'SFM_SP_PAIR_MAX_DISTANCE="30"\n')
            self.assertEqual(execute("prepare").returncode, 0)
            result = subprocess.run(
                ["bash", str(REPO_ROOT / "scripts/local/images_to_3dgs.sh"), str(output / "panoramax_images_config.sh"),
                 "--images", str(output / "panoramax_images"), "--validate-only"],
                cwd=root, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_redo_rejects_phases_other_than_merge_and_train_block(self):
        with tempfile.TemporaryDirectory() as temporary:
            _output, _config, _log, execute = write_harness(Path(temporary))
            result = execute("prepare", "--redo")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--redo nécessite", result.stderr)


if __name__ == "__main__":
    unittest.main()
