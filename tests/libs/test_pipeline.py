import json
import io
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import tarfile
import unittest

from tests.constants import TRAIN_NUM_ITER, TRAIN_SP_CAP_MAX, TRAIN_SP_QUALITY

from PIL import Image


SOURCE = Path(__file__).resolve().parents[2] / "tools/libs"
# Centres caméra locaux (m, ENU) du sparse factice ; add_gps écrit les GPS correspondants.
GPS_LOCAL_OFFSETS = {"root.jpg": (0.0, 0.0, 0.0), "h00/photo.jpg": (40.0, 5.0, 2.0),
                     "h01/photo.jpg": (-10.0, 30.0, -1.0), "h01/photo2.jpg": (25.0, -20.0, 3.0)}


def _dms(value):
    degrees = int(value)
    minutes = (value - degrees) * 60
    return (degrees, minutes, 0.0)


class ImagesPipelineTest(unittest.TestCase):
    def test_image_mask_without_segmentation_reaches_sfm_and_training(self):
        fixed = self.root / "fixed.png"
        image = Image.new("L", (2, 2), 255)
        image.putpixel((0, 0), 0)
        image.save(fixed)
        self.append(f'IMAGE_MASK="{fixed}"\nSFM_MASKS=off\nTRAIN_MASKS=off')
        self.assert_ok(self.run_pipeline())
        commands = self.commands()
        self.assertFalse(any(command[0] == "generate_masks.py" for command in commands))
        sfm = next(command for command in commands if command[:2] == ["spirula", "sfm"])
        self.assertIn("--masks", sfm)
        train = next(command for command in commands if command[:2] == ["spirula", "train"])
        self.assertEqual(train[train.index("--load-masks") + 1], "1")
        self.assertEqual(train[train.index("--mask-mode") + 1], "segment_and_ignore")
        self.assertNotIn("--mask-encoding", train)
        with Image.open(self.output / "train_masks_ternary/root.jpg.png") as mask:
            self.assertEqual(mask.getpixel((0, 0)), 0)
            self.assertEqual(mask.getpixel((1, 0)), 255)

    def test_bbox_requires_georeferencing_and_valid_bounds(self):
        original = self.config.read_text()
        for extra, message in (
            ('BBOX="0,0,1,1"\nGEOREF_FROM_EXIF=false\n', "géoréférencement"),
            ('BBOX="0,0,0,1"\n', "BBOX="),
            ('BBOX="0,0,1,1"\nBBOX_MARGIN=-1\n', "BBOX_MARGIN"),
        ):
            with self.subTest(extra=extra):
                self.config.write_text(original + extra)
                result = self.run_pipeline("--validate-only")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.output.exists())

    def test_images_reject_panoramax_parameters_before_local_or_slurm_work(self):
        original = self.config.read_text()
        for assignment in ('PANORAMAX_BBOX_EPSG="2154"', 'PANORAMAX_BBOX=""',
                           'PANORAMAX_CUSTOM_SETTING="value"'):
            for slurm in (False, True):
                with self.subTest(assignment=assignment, slurm=slurm):
                    self.config.write_text(original + assignment + "\n")
                    result = self.run_pipeline(slurm=slurm)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(assignment.split("=")[0], result.stderr)
                    self.assertFalse(self.output.exists())

    def test_lidar_colmap_is_partition_source_and_cleanup_is_after_merge(self):
        wrapper = self.bin/"python"
        stub = (
            "if name == 'pipeline_options.py' and args[1] in ('preflight','prepare','check','clean'):\n"
            "    phase=args[1]\n"
            "    if phase != 'preflight':\n"
            "        with open(os.environ['TEST_EVENTS'],'a') as log:\n"
            "            log.write(json.dumps(['lidar',phase])+'\\n')\n"
            "    if phase == 'prepare':\n"
            "        workspace=Path(get('--workspace')); model=Path(get('--model'))\n"
            "        shutil.copytree(model, workspace/'colmap_lidar')\n"
            "        (workspace/'lidar').mkdir()\n"
            "        (workspace/'lidar/colmap_inputs.json').write_text('{}')\n"
            "    if phase == 'clean':\n"
            "        assert Path(get('--splat')).is_file()\n"
            "    sys.exit(0)\n"
        )
        text = wrapper.read_text().replace("if name not in known:", stub+"if name not in known:")
        text = text.replace('expected = "/georef/0" if (os.environ.get("GEOREF_GPX_FILE") or os.environ.get("TEST_GPS_SPARSE")) else "/sfm/sparse/0"',
                            'expected = "/colmap_lidar"')
        text = text.replace('"/sfm/sparse/0/points3D.bin"', '"/colmap_lidar/points3D.bin"')
        wrapper.write_text(text)
        self.append("LIDAR_COLMAP_ALIGN=true\nLIDAR_COLMAP_INJECT=true\nLIDAR_CLEAN=true")
        self.assert_ok(self.run_pipeline())
        events = [json.loads(line) for line in self.events.read_text().splitlines()]
        prepare = next(i for i, event in enumerate(events) if event == ["lidar", "prepare"])
        split = next(i for i, event in enumerate(events) if event[0] == "colmap_split_blocks.py")
        merge = next(i for i, event in enumerate(events) if event[0] == "merge_splats.py")
        clean = next(i for i, event in enumerate(events) if event == ["lidar", "clean"])
        self.assertLess(prepare, split)
        self.assertLess(merge, clean)
        report = json.loads((self.output/"pipeline_report.json").read_text())
        runs = report["runs"]
        self.assertTrue(all(run["status"] == "completed" for run in runs))
        images = next(run for run in runs if run["pipeline"].startswith("images_to_3dgs:"))
        self.assertTrue(any(p["name"] == "fusion des splats des blocs" for p in images["phases"]))
        self.assertTrue(all(p["duration_seconds"] >= 0 for p in images["phases"]))

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.images = self.root / "source images"
        for name in ("root.jpg", "h00/photo.jpg", "h01/photo.jpg"):
            path = self.images / name
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (2, 2)).save(path)
        (self.images / "notes.txt").write_text("not an image")
        self.output = self.root / "output with spaces"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.events = self.root / "events.jsonl"
        self.jobs = self.root / "jobs.json"
        self.model = self.root / "sam3.ggml"
        self.model.write_bytes(b"model")
        self.config = self.root / "config with spaces.sh"
        self.config.write_text(
            f'SFM_IMAGES_DIR="{self.images}"\nOUTPUT_DIR="{self.output}"\n'
            f'SPIRULA_BIN="{self.bin / "spirula"}"\nPYTHON_BIN="{self.bin / "python"}"\n'
            'COLMAP_METHOD="spirula"\n'
            'SFM_MASKS=on\nTRAIN_MASKS=on\n'
            f'TRAIN_MASKS_SPIRULA_MODEL="{self.model}"\nMASKS_ACCEPT_LICENSE=true\n'
            'NUM_GPUS=2\nSPLIT_NUM_BLOCKS=4\n'
        )
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}",
                        TEST_EVENTS=str(self.events), TEST_JOBS=str(self.jobs),
                        SLURM_TMPDIR=str(self.root))
        for key in ("SLURM_JOB_ID", "SLURM_ARRAY_TASK_ID", "SLURM_ARRAY_JOB_ID"):
            self.env.pop(key, None)
        self.tool("python", f"#!{sys.executable}\n" + r'''
import json, os
from pathlib import Path
import shutil, struct, sys
args = sys.argv[1:]
name = Path(args[0]).name if args else ""
known = {"generate_masks.py", "colmap_split_blocks.py", "gpx_to_positions.py", "georef_gps.py", "export_ply.py",
         "merge_splats.py", "filter_sparse_density.py", "hloc_reconstruct.py"}
def get(flag): return args[args.index(flag) + 1]
if name == "georef_gps.py" and "gpx_positions" not in " ".join(args):
    os.execv(sys.executable, [sys.executable, *args])
if name not in known:
    os.execv(sys.executable, [sys.executable, *args])
with open(os.environ["TEST_EVENTS"], "a") as log:
    log.write(json.dumps([name, *args[1:]]) + "\n")
if os.environ.get("TEST_FAIL_TOOL") == name:
    sys.exit(7)
if name == "filter_sparse_density.py":
    if "--version" in args:
        os.execv(sys.executable, [sys.executable, *args])
    expected = "/georef/0" if (os.environ.get("GEOREF_GPX_FILE") or os.environ.get("TEST_GPS_SPARSE")) else "/sfm/sparse/0"
    assert get("--input").endswith(expected)
    os.execv(sys.executable, [sys.executable, *args])
if name == "generate_masks.py":
    from PIL import Image
    source, output = Path(get("--images")), Path(get("--output"))
    prefix = "SFM_MASKS" if output.name == "feature_masks" else "TRAIN_MASKS"
    if prefix == "SFM_MASKS":
        assert get("--labels") == ",".join(sorted(os.environ["SFM_MASKS_LABELS"].split(",")))
    else:
        groups = {os.environ.get("TRAIN_MASKS_IGNORE_LABELS", ""), os.environ.get("TRAIN_MASKS_EMPTY_LABELS", "sky")}
        assert set(get("--labels").split(",")) <= set(",".join(groups).split(","))
    assert get("--backend") == os.environ[prefix + "_BACKEND"]
    assert float(get("--confidence")) == float(os.environ[prefix + "_CONFIDENCE"])
    assert float(get("--max-masked-fraction")) == float(os.environ[prefix + "_MAX_FRACTION"])
    if get("--backend") == "spirula":
        assert "--accept-spirula-license" in args
        assert get("--model") == os.environ[prefix + "_SPIRULA_MODEL"]
        assert get("--spirula-device") == os.environ["SPIRULA_DEVICE"]
    else:
        assert "--accept-spirula-license" not in args
        assert get("--model") == os.environ[prefix + "_MODEL"]
        assert get("--device") == os.environ[prefix + "_DEVICE"]
    names = sorted(p.relative_to(source).as_posix() for p in source.rglob("*.jpg"))
    output.mkdir(parents=True, exist_ok=True)
    for relative in names:
        target = output / (relative + ".png")
        target.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(source / relative) as image:
            Image.new("L", image.size, 255).save(target)
    (output / "masks.json").write_text(json.dumps({
        "status": "complete", "settings": {"labels": get("--labels")}, "images": names}))
elif name == "gpx_to_positions.py":
    assert get("--sparse").endswith("/sfm/sparse/0")
    assert get("--view-prefix") == "h00"
    if os.environ.get("TEST_GEOREF_AMBIGUOUS") == "1" and "--allow-uncertain" not in args:
        sys.exit("[ERREUR] Positions depuis le GPX : Recalage GPX ambigu")
    if float(os.environ.get("TEST_GEOREF_ERROR", "0.01")) > 0.08:
        sys.exit("[ERREUR] Positions depuis le GPX : erreur normalisée > 0.08")
    Path(get("--output")).parent.mkdir(parents=True, exist_ok=True)
    Path(get("--output")).write_text("# origin_lat 48.87\n# origin_lon 2.34\n# origin_alt 50\n")
    Path(get("--report")).write_text("{}")
elif name == "georef_gps.py":
    assert get("--crs") == "EPSG:2154"
    if "--output" in args:
        assert get("--mode") == "align"
        model = Path(get("--output"))
        model.mkdir(parents=True)
        for file in ("cameras.bin", "images.bin", "points3D.bin"):
            shutil.copyfile(Path(get("--sparse")) / file, model / file)
        (model / "georef_stats.json").write_text(json.dumps({
            "status": "georeferenced",
            "output_reference": {"type": "local_ENU", "units": "meters",
                "axes": ["East", "North", "Up"], "origin_lat_lon_height": [48.87, 2.34, 50.0]}}))
elif name == "colmap_split_blocks.py":
    expected = "/georef/0" if (os.environ.get("GEOREF_GPX_FILE") or os.environ.get("TEST_GPS_SPARSE")) else "/sfm/sparse/0"
    if os.environ.get("SFM_FILTER_DENSITY") == "true":
        expected = "/sparse_clean"
    assert get("--input").endswith(expected)
    output = Path(get("--output"))
    count = int(get("--num-blocks"))
    for i in range(count):
        block = output / f"block_{i:03d}"
        block.mkdir(parents=True)
        for file in ("cameras.bin", "images.bin", "points3D.bin"):
            (block / file).write_bytes(b"colmap")
        # Un point valide pour la région ROI du sparse (sparse_roi.py).
        (block / "points3D.bin").write_bytes(struct.pack("<Q", 1) + struct.pack("<QdddBBBdQ", 1, 0, 0, 0, 1, 2, 3, 0.1, 0))
    (output / "manifest.json").write_text(json.dumps({
        "blocks": list(range(count)),
        "parameters": {"overlap_max_fraction": float(get("--overlap-max-fraction"))}}))
elif name == "export_ply.py":
    assert get("--filter-mode") == "apply"
    Path(get("--output")).write_bytes(b"raw-splat")
elif name == "merge_splats.py":
    paths = args[1:args.index("--output")]
    assert len(paths) == int(os.environ.get("SPLIT_NUM_BLOCKS", "4")), paths
    assert all(p.endswith(".splat") and ".bbox." not in p for p in paths), paths
    assert all(Path(p).read_bytes() == b"raw-splat" for p in paths), paths
    Path(get("--output")).write_bytes(b"merged")
''')
        self.tool("spirula", f"#!{sys.executable}\n" + r'''
import json, os
from pathlib import Path
import sys
args = sys.argv[1:]
def get(flag): return args[args.index(flag) + 1]
with open(os.environ["TEST_EVENTS"], "a") as log:
    log.write(json.dumps(["spirula", *args]) + "\n")
if args[0] == "sfm":
    if get("--pairs") == "sequential":
        assert get("--sequence") == "."
    else:
        assert "--sequence" not in args
    assert "--data-type" not in args
    assert get("--camera-mode") == "folder"
    assert get("--metric-gps") in ("none", "horizontal", "full")
    assert ("--sensor-pairs" in args) == (get("--metric-gps") != "none")
    if "--sensor-pairs" in args:
        assert get("--sensor-pair-radius") == "30"
    for flag, variable in (
        ("--max-error", "SFM_MAX_ERROR"), ("--min-inliers", "SFM_MIN_INLIERS"),
        ("--min-tri-angle", "SFM_MIN_TRI_ANGLE"), ("--ba-loss", "SFM_SP_BA_LOSS"),
        ("--ba-loss-param", "SFM_SP_BA_LOSS_PARAM"),
    ):
        assert get(flag) == os.environ[variable]
    assert get("--reuse-matches") == ("auto" if os.environ.get("PIPELINE_RESUME") == "true" else "redo")
    split_pass = args[2].endswith("sfm_cameras/images")
    if split_pass:
        if os.environ["SFM_MASKS"] == "on" or os.environ.get("IMAGE_MASK"):
            assert get("--masks").endswith("sfm_cameras/masks")
            assert Path(get("--masks"), "cam_01/h01/photo.jpg.png").is_file()
    elif os.environ["SFM_MASKS"] == "on" or os.environ.get("IMAGE_MASK"):
        if os.environ.get("PIPELINE_RESUME") == "true":
            assert Path(get("--masks"), "root.jpg.png").is_file()
        else:
            assert Path(get("--masks"), "masks.json").is_file()
    else:
        assert "--masks" not in args
    import struct
    SPARSE_LOCAL_OFFSETS = {"root.jpg": (0.0, 0.0, 0.0), "h00/photo.jpg": (40.0, 5.0, 2.0),
                            "h01/photo.jpg": (-10.0, 30.0, -1.0), "h01/photo2.jpg": (25.0, -20.0, 3.0)}
    def write_model(sparse, names):
        sparse.mkdir(parents=True, exist_ok=True)
        (sparse / "cameras.bin").write_bytes(
            struct.pack("<QIiQQ3d", 1, 1, 0, 2, 2, 2, 1, 1))
        images = struct.pack("<Q", len(names))
        points = [(0.0, 0.0, 10.0)]
        if os.environ.get("TEST_DENSE_POINTS") == "1":
            points = [(x * 0.2, y * 0.2, 10.0) for x in range(-3, 4) for y in range(-3, 4)]
        for index, image in enumerate(names, 1):
            # Centres caméra distincts et non alignés (recalage non dégénéré) ; cf. add_gps.
            tx, ty, tz = SPARSE_LOCAL_OFFSETS.get(image, (0, 0, 0))
            images += struct.pack("<I7dI", index, 1, 0, 0, 0, -tx, -ty, -tz, 1) + image.encode() + b"\0"
            if index == 1 or len(points) > 1:
                observations = [(0.5, 0.5, 1)] if len(points) == 1 else [
                    (0.1 + 0.3 * (i % 7), 0.1 + 0.3 * (i // 7), i + 1) for i in range(len(points))]
                images += struct.pack("<Q", len(observations)) + b"".join(
                    struct.pack("<ddq", *observation) for observation in observations)
            else:
                images += struct.pack("<Q", 0)
        (sparse / "images.bin").write_bytes(images)
        body = struct.pack("<Q", len(points))
        for index, (x, y, z) in enumerate(points, 1):
            views = len(names) if len(points) > 1 else 1
            body += struct.pack("<QdddBBBdQ", index, x, y, z, 120, 130, 140, 0.1, views)
            body += b"".join(struct.pack("<II", view, index - 1) for view in range(1, views + 1))
        (sparse / "points3D.bin").write_bytes(body)
    sparse = Path(get("--output")) / "sparse/0"
    if split_pass:
        write_model(sparse, ["cam_00/root.jpg", "cam_00/h00/photo.jpg", "cam_01/h01/photo.jpg"])
    elif os.environ.get("TEST_CAMERA_SPLIT") == "1":
        write_model(sparse, ["root.jpg", "h00/photo.jpg"])
        write_model(sparse.parent / "1", ["h01/photo.jpg"])
    elif os.environ.get("TEST_DENSE_POINTS") == "1":
        write_model(sparse, ["root.jpg", "h00/photo.jpg"])
    elif os.environ.get("TEST_GPS_SPARSE") == "1":
        write_model(sparse, ["root.jpg", "h00/photo.jpg", "h01/photo.jpg", "h01/photo2.jpg"])
    else:
        write_model(sparse, ["root.jpg"])
    if os.environ.get("TEST_INVALID_SPARSE") == "1":
        (sparse / "points3D.bin").write_bytes(b"interrupted")
    elif os.environ.get("TEST_INVALID_SPARSE") == "tracks":
        path = sparse / "points3D.bin"
        path.write_bytes(path.read_bytes()[:-4] + struct.pack("<I", 7))
else:
    assert get("--cap-max") == "__TRAIN_SP_CAP_MAX__"
    assert get("--num-iterations") == "__TRAIN_NUM_ITER__"
    assert get("--quality") == "__TRAIN_SP_QUALITY__"
    output = Path(get("--output-dir-prefix"))
    data = Path(get("--data"))
    if os.environ["TRAIN_MASKS"] == "on" or os.environ.get("IMAGE_MASK"):
        assert get("--mask-mode") == "segment_and_ignore"
        assert "--mask-encoding" not in args
        expected = "train_masks_ternary"
        assert (data / "masks").resolve() == (Path(os.environ["OUTPUT_DIR"]) / expected).resolve()
    else:
        assert get("--load-masks") == "0"
        assert "--mask-dir" not in args
    assert (data / "images").resolve() == (Path(os.environ["OUTPUT_DIR"]) / "images").resolve()
    if os.environ.get("TEST_FAIL_BLOCK") == data.name:
        sys.exit(9)
    splats = output / "chkpt"
    ckpt = splats / "step-__TRAIN_NUM_ITER_PADDED__.ckpt"
    ckpt.mkdir(parents=True)
    (ckpt / "splat.ply").write_bytes(b"ply")
    (splats / "scene_transform.json").write_text("{}")
''')
        self.tool("srun", "#!/usr/bin/env bash\nset -euo pipefail\n"
                  '[[ "$1" == --unbuffered && "$2" == --export=ALL ]]\nshift 2\nexec "$@"\n')
        self.tool("nvidia-smi", "#!/bin/sh\necho 'GPU test'\n")
        self.tool("scancel", '#!/bin/sh\nprintf "%s\\n" "$@" > "$TEST_JOBS.cancelled"\n')
        self.tool("sbatch", f"#!{sys.executable}\n" + r'''
import concurrent.futures, json, os
from pathlib import Path
import shutil, subprocess, sys
record = Path(os.environ["TEST_JOBS"])
jobs = json.loads(record.read_text()) if record.exists() else []
args = sys.argv[1:]
job = str(100 + len(jobs))
if os.environ.get("TEST_SUBMIT_FAIL_AT") == str(len(jobs) + 1):
    sys.exit(3)
jobs.append(args)
record.write_text(json.dumps(jobs))
print(job + ";cluster", flush=True)
results = {}
def execute(index):
    if index in results:
        return results[index]
    args = jobs[index]
    flags = dict(arg[2:].split("=", 1) for arg in args if arg.startswith("--") and "=" in arg)
    if "dependency" in flags:
        dependencies = flags["dependency"].split(":")[1:]
        for dependency in dependencies:
            status = execute(int(dependency) - 100)
            if status:
                results[index] = status
                return status
    def run(task=None):
        env = dict(os.environ, SLURM_JOB_ID=str(index + 100),
                   SLURM_CPUS_PER_TASK=flags["cpus-per-task"])
        if task is not None:
            env.update(SLURM_ARRAY_JOB_ID=str(index + 100), SLURM_ARRAY_TASK_ID=str(task))
        spool = record.parent / f"spooled-{index}-{task}.sh"
        shutil.copyfile(args[-5], spool)
        result = subprocess.run(["bash", str(spool), *args[-4:]], env=env, cwd=flags["chdir"],
                                capture_output=True, text=True)
        def path(value):
            return value.replace("%j", str(index + 100)).replace(
                "%A", str(index + 100)).replace("%a", str(task))
        Path(path(flags["output"])).write_text(result.stdout)
        Path(path(flags["error"])).write_text(result.stderr)
        return result.returncode
    if "array" in flags:
        span, limit = flags["array"].split("%")
        end = int(span.split("-")[1])
        with concurrent.futures.ThreadPoolExecutor(max_workers=int(limit)) as pool:
            status = max(pool.map(run, range(end + 1)))
    else:
        status = run()
    results[index] = status
    return status
if "--wait" in args:
    sys.exit(execute(len(jobs) - 1))
''')

    def tool(self, name, content):
        path = self.bin / name
        content = (content.replace("__TRAIN_NUM_ITER_PADDED__", str(TRAIN_NUM_ITER).zfill(9))
                   .replace("__TRAIN_NUM_ITER__", str(TRAIN_NUM_ITER))
                   .replace("__TRAIN_SP_CAP_MAX__", str(TRAIN_SP_CAP_MAX))
                   .replace("__TRAIN_SP_QUALITY__", TRAIN_SP_QUALITY))
        path.write_text(content)
        path.chmod(0o755)

    def append(self, text):
        with self.config.open("a") as stream:
            stream.write(text + "\n")

    def add_gps(self, altitude_images=()):
        from PIL import Image

        self.env["TEST_GPS_SPARSE"] = "1"
        extra = self.images / "h01/photo2.jpg"
        if not extra.exists():
            Image.new("RGB", (2, 2)).save(extra)
        altitude_images = {name for name in altitude_images}
        for path in sorted(self.images.rglob("*.jpg")):
            east, north, up = GPS_LOCAL_OFFSETS[path.relative_to(self.images).as_posix()]
            index = path.name
            lat = 48.0 + north / 111320.0
            lon = 2.0 + east / (111320.0 * 0.6691)
            gps = {1: "N", 2: _dms(lat), 3: "E", 4: _dms(lon)}
            if path.relative_to(self.images).as_posix() in altitude_images:
                gps.update({5: 0, 6: 100 + up})
            exif = Image.Exif()
            exif[34853] = gps
            Image.new("RGB", (2, 2)).save(path, exif=exif)

    def run_pipeline(self, *args, slurm=False):
        return subprocess.run(
            ["bash", str(SOURCE / "launch.sh" if slurm else SOURCE.parents[1] / "scripts" / "local" / "images_to_3dgs.sh"),
             str(self.config), *args],
            env=self.env, cwd=self.root, capture_output=True, text=True, timeout=40)

    def commands(self):
        return [json.loads(line) for line in self.events.read_text().splitlines()]

    def assert_ok(self, result):
        logs = ""
        if (self.output / "logs").exists():
            logs = "\n".join(
                f"--- {path.name} ---\n{path.read_text()}"
                for path in (self.output / "logs").glob("*.err")
            )
            logs += "\n".join(
                f"--- {path.name} ---\n{path.read_text()}"
                for path in (self.output / "logs").glob("*.out")
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr + logs)

    def test_local_full_run_reuse_and_merge_only(self):
        self.assert_ok(self.run_pipeline())
        self.assertEqual((self.output / "scene.splat").read_bytes(), b"merged")
        self.assertFalse((self.output / "georef").exists())
        self.assertFalse((self.output / "scene.georef.json").exists())
        selected = self.output / "images"
        for name in ("root.jpg", "h00/photo.jpg", "h01/photo.jpg"):
            self.assertTrue((selected / name).is_symlink())
        commands = self.commands()
        self.assertEqual(sum(cmd[:2] == ["spirula", "sfm"] for cmd in commands), 1)
        self.assertEqual(sum(cmd[:2] == ["spirula", "train"] for cmd in commands), 4)
        self.assertEqual([cmd[0] for cmd in commands][-1:], ["merge_splats.py"])
        self.assert_ok(self.run_pipeline())
        commands = self.commands()
        self.assertEqual(sum(cmd[:2] == ["spirula", "train"] for cmd in commands), 4)
        before = len(commands)
        self.assert_ok(self.run_pipeline("--phase", "merge"))
        self.assertEqual([cmd[0] for cmd in self.commands()[before:]], ["merge_splats.py"])
        self.assertEqual((self.output / "gs/block_000/splats/block_000.splat").read_bytes(),
                         b"raw-splat")

    def test_splats_per_image_applies_to_images_pipeline_blocks(self):
        self.append("TRAIN_SP_SPLATS_PER_IMAGE=200\nTRAIN_SP_CAP_MAX=1000")
        wrapper = self.bin / "python"
        wrapper.write_text(wrapper.read_text().replace(
            '(block / file).write_bytes(b"colmap")',
            '(block / file).write_bytes(__import__("struct").pack("<Q", 3) if file == "images.bin" else b"colmap")'
        ))
        spirula = self.bin / "spirula"
        spirula.write_text(spirula.read_text().replace(
            'assert get("--cap-max") == "2000000"', 'assert get("--cap-max") == "600"'
        ))
        self.assert_ok(self.run_pipeline())
        trains = [cmd for cmd in self.commands() if cmd[:2] == ["spirula", "train"]]
        self.assertEqual(len(trains), 4)
        self.assertTrue(all(cmd[cmd.index("--cap-max") + 1] == "600" for cmd in trains))

    def test_invalid_budget_and_cleanup_settings_fail_before_creating_outputs(self):
        original = self.config.read_text()
        for setting in ("TRAIN_SP_SPLATS_PER_IMAGE=0", "PIPELINE_CLEANUP_ON_SUCCESS=yes"):
            with self.subTest(setting=setting):
                self.config.write_text(original + "\n" + setting + "\n")
                result = self.run_pipeline()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(setting.split("=")[0], result.stderr)
                self.assertFalse(self.output.exists())

    def test_success_cleanup_preserves_results_sources_and_training_logs(self):
        self.append("PIPELINE_CLEANUP_ON_SUCCESS=true")
        self.assert_ok(self.run_pipeline())
        self.assertEqual((self.output / "scene.splat").read_bytes(), b"merged")
        self.assertTrue((self.output / "scene.metadata.json").is_file())
        self.assertTrue((self.output / "scene.pipeline_report.json").is_file())
        for name in ("sfm", "blocks", "gs", "images", "train_masks"):
            self.assertFalse((self.output / name).exists(), name)
        self.assertTrue((self.images / "root.jpg").is_file())
        self.assertTrue((self.output / "logs/all-all.log").is_file())
        self.assertTrue(list((self.output / "logs/artifacts").rglob("train.log")))

    def test_failure_does_not_cleanup_intermediates(self):
        self.append("PIPELINE_CLEANUP_ON_SUCCESS=true")
        self.env["TEST_FAIL_TOOL"] = "merge_splats.py"
        result = self.run_pipeline()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.output / "gs/block_000/splats/block_000.splat").is_file())
        self.assertTrue((self.output / "sfm").is_dir())
        self.assertFalse((self.output / "logs/cleanup.json").exists())

    def test_slurm_cleanup_waits_for_final_merge(self):
        self.append("PIPELINE_CLEANUP_ON_SUCCESS=true")
        self.assert_ok(self.run_pipeline("--wait", slurm=True))
        self.assertEqual((self.output / "scene.splat").read_bytes(), b"merged")
        self.assertTrue((self.output / "scene.metadata.json").is_file())
        self.assertFalse((self.output / "blocks").exists())
        self.assertFalse((self.output / "gs").exists())
        self.assertTrue((self.output / "logs/cleanup.json").is_file())
        self.assertTrue((self.images / "root.jpg").is_file())

    def test_redo_merge_reruns_only_merge(self):
        self.assert_ok(self.run_pipeline())
        before = len(self.commands())
        self.assert_ok(self.run_pipeline("--phase", "merge", "--redo"))
        commands = self.commands()[before:]
        self.assertEqual(sum(cmd[:2] == ["spirula", "train"] for cmd in commands), 0)
        self.assertEqual([cmd[0] for cmd in commands], ["merge_splats.py"])
        self.assertEqual((self.output / "scene.splat").read_bytes(), b"merged")

    def test_redo_train_block_cleans_block_and_downstream_outputs(self):
        self.assert_ok(self.run_pipeline())
        before = len(self.commands())
        self.assert_ok(self.run_pipeline("--phase", "train-block", "--block", "1", "--redo"))
        commands = self.commands()[before:]
        self.assertEqual(sum(cmd[:2] == ["spirula", "train"] for cmd in commands), 1)
        self.assertFalse((self.output / "scene.splat").exists())
        self.assertTrue((self.output / "gs/block_000/.export_done").exists())

    def test_redo_all_reruns_sfm_and_training_and_keeps_masks(self):
        self.assert_ok(self.run_pipeline())
        (self.output / "feature_masks").mkdir(exist_ok=True)
        (self.output / "feature_masks" / "keep.png").write_bytes(b"mask")
        before = len(self.commands())
        self.assert_ok(self.run_pipeline("--redo"))
        commands = self.commands()[before:]
        self.assertTrue(any(cmd[:2] == ["spirula", "sfm"] for cmd in commands))
        self.assertTrue(any(cmd[:2] == ["spirula", "train"] for cmd in commands))
        self.assertEqual((self.output / "feature_masks" / "keep.png").read_bytes(), b"mask")

    def test_redo_rejects_unsupported_phase(self):
        result = self.run_pipeline("--phase", "mask-sfm", "--redo")
        self.assertNotEqual(result.returncode, 0)

    def test_exif_gps_enables_full_metric_reconstruction(self):
        self.add_gps(altitude_images=("root.jpg", "h00/photo.jpg", "h01/photo.jpg", "h01/photo2.jpg"))
        result = self.run_pipeline("--phase", "prepare")
        self.assert_ok(result)
        sfm = next(command for command in self.commands() if command[:2] == ["spirula", "sfm"])
        self.assertEqual(sfm[sfm.index("--metric-gps") + 1], "full")
        self.assertEqual(sfm[sfm.index("--sensor-pair-radius") + 1], "30")
        gps = json.loads((self.output / "inputs.json").read_text())["gps_exif"]
        self.assertEqual(gps["status"], "available")
        self.assertEqual(gps["geotagged_images"], 4)
        self.assertEqual(gps["altitude_images"], 4)
        self.assertEqual(gps["metric_gps"], "full")

    def test_georef_from_exif_can_be_disabled(self):
        self.add_gps(altitude_images=("root.jpg", "h00/photo.jpg", "h01/photo.jpg"))
        self.env.pop("TEST_GPS_SPARSE", None)
        self.append("GEOREF_FROM_EXIF=false")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertEqual((self.output / ".georef_mode").read_text().strip(), "none")
        self.assertFalse((self.output / "georef").exists())

    def test_nerfstudio_missing_torch_stops_before_preparation(self):
        (self.root / "torch.py").write_text('raise ImportError("test: torch absent")\n')
        self.env["PYTHONPATH"] = str(self.root)
        self.append("TRAIN_BACKEND=nerfstudio\nTRAIN_MASKS=off\nSFM_MASKS=off")
        result = self.run_pipeline()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Nerfstudio exige PyTorch", result.stdout + result.stderr)
        self.assertFalse((self.output / "inputs.json").exists())
        self.assertFalse(self.events.exists())

    def test_nerfstudio_prepares_semantic_train_masks_and_independent_native_sfm_masks(self):
        semantic_model = self.root / "mask2former"
        semantic_model.mkdir()
        (semantic_model / "config.json").write_text('{"model_type":"mask2former"}')
        self.append(
            "TRAIN_BACKEND=nerfstudio\nTRAIN_MASKS_BACKEND=segmentation\n"
            f'TRAIN_MASKS_MODEL="{semantic_model}"\n'
            f'TRAIN_MASKS_PYTHON="{self.bin / "python"}"\n'
            "TRAIN_MASKS_IGNORE_LABELS=sky\n"
            "SFM_MASKS_BACKEND=spirula\n"
        )
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        masks = [cmd for cmd in self.commands() if cmd[0] == "generate_masks.py"]
        self.assertEqual(len(masks), 2)
        self.assertEqual({cmd[cmd.index("--backend") + 1] for cmd in masks},
                         {"spirula", "segmentation"})
        self.assertTrue((self.output / "train_masks/root.jpg.png").is_file())

    def test_nerfstudio_refuses_native_sam_training_mask_configuration(self):
        self.append("TRAIN_BACKEND=nerfstudio\nTRAIN_MASKS_BACKEND=spirula\n"
                    "TRAIN_MASKS_IGNORE_LABELS=sky")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Mask2Former ou SegFormer", result.stdout + result.stderr)
        self.assertFalse((self.output / "inputs.json").exists())

    def test_mvs_refuses_equirectangular_camera_model_at_validation(self):
        self.append("COLMAP_USE_MVS=true\nSFM_CAMERA_MODEL=equirectangular")
        result = self.run_pipeline("--validate-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("COLMAP_USE_MVS=true est incompatible avec SFM_CAMERA_MODEL=equirectangular",
                      result.stdout + result.stderr)

    def test_missing_exif_altitude_rejects_georeferencing(self):
        self.add_gps(altitude_images=("root.jpg",))
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Altitude GPS absente", result.stdout + result.stderr)

    def test_nonrecursive_and_input_override(self):
        self.append('SFM_IMAGES_RECURSIVE=false\nSFM_IMAGES_DIR="/does/not/exist"')
        self.assert_ok(self.run_pipeline("--images", str(self.images), "--phase", "prepare"))
        names = [p.relative_to(self.output / "images").as_posix()
                 for p in (self.output / "images").rglob("*.jpg")]
        self.assertEqual(names, ["root.jpg"])
        self.assertEqual(len(json.loads((self.output / "inputs.json").read_text())["images"]), 1)

    def test_density_filter_local_and_slurm_with_gpx_and_reuse(self):
        self.env["TEST_DENSE_POINTS"] = "1"
        self.append("SFM_FILTER_DENSITY=true\nNUM_CPUS=8")
        self.assert_ok(self.run_pipeline())
        filtered = self.output / "sparse_clean"
        self.assertTrue((filtered / ".density_done").is_file())
        self.assertEqual((filtered / ".density_done").read_text().strip(), "2 0.75 0.25 0.0005 0.9995 0.995 2")
        self.assertTrue((filtered / "density_report.json").is_file())
        report = json.loads((filtered / "density_report.json").read_text())
        self.assertEqual(report["algorithm_version"], 2)
        self.assertEqual(report["parameters"]["far_support_rate"], 0.25)
        filter_commands = [cmd for cmd in self.commands()
                           if cmd[0] == "filter_sparse_density.py" and "--input" in cmd]
        self.assertEqual(len(filter_commands), 1)
        self.assertEqual(filter_commands[0][filter_commands[0].index("--workers") + 1], "8")
        raw = (self.output / "sfm/sparse/0/points3D.bin").read_bytes()
        self.assert_ok(self.run_pipeline())
        self.assertEqual(sum(cmd[0] == "filter_sparse_density.py" and "--input" in cmd
                             for cmd in self.commands()), 1)
        self.assertEqual((self.output / "sfm/sparse/0/points3D.bin").read_bytes(), raw)
        # A separate Slurm workspace exercises GPX -> split -> export -> merge.
        self.output = self.root / "filtered-gpx"
        gpx = self.root / "track.gpx"
        gpx.write_text("<gpx/>")
        self.add_gps(altitude_images=("root.jpg", "h00/photo.jpg", "h01/photo.jpg"))
        self.append(f'OUTPUT_DIR="{self.output}"\nGEOREF_GPX_FILE="{gpx}"\n'
                    'GEOREF_VIEW_PREFIX=h00')
        self.assert_ok(self.run_pipeline("--wait", slurm=True))
        self.assertTrue((self.output / "scene.splat").is_file())
        names = [cmd[0] for cmd in self.commands()]
        sfm = next(cmd for cmd in self.commands() if cmd[:2] == ["spirula", "sfm"])
        self.assertEqual(sfm[sfm.index("--metric-gps") + 1], "none")
        self.assertNotIn("--sensor-pairs", sfm)
        georef = names.index("gpx_to_positions.py")
        self.assertLess(georef, names.index("filter_sparse_density.py", georef))
        self.assertTrue((self.output / "sparse_clean/.density_done").is_file())

    def test_single_block_export_uses_sparse_clean_directly(self):
        self.env["TEST_DENSE_POINTS"] = "1"
        self.append("SFM_FILTER_DENSITY=true\nSPLIT_NUM_BLOCKS=1")
        self.assert_ok(self.run_pipeline())
        exports = [cmd for cmd in self.commands() if cmd[0] == "export_ply.py"]
        self.assertEqual(len(exports), 1)
        self.assertEqual(exports[0][exports[0].index("--points") + 1],
                         str(self.output / "sparse_clean/points3D.bin"))
        trains = [cmd for cmd in self.commands() if cmd[:2] == ["spirula", "train"]]
        self.assertEqual(len(trains), 1)

    def test_density_filter_failures_stop_before_split_and_marking_complete(self):
        self.append("SFM_FILTER_DENSITY=true")
        self.env["TEST_FAIL_TOOL"] = "filter_sparse_density.py"
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.output / "blocks").exists())
        self.assertFalse((self.output / "sparse_clean/.density_done").exists())
        self.assertFalse((self.output / ".prepare_done").exists())

    def test_density_setting_changes_refuse_existing_blocks(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertNotIn("SFM_FILTER_DENSITY",
                         json.loads((self.output / "inputs.json").read_text())["settings"])
        self.append("SFM_FILTER_DENSITY=true\nPIPELINE_RESUME=true")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.output / "sparse_clean").exists())

    def test_invalid_density_flag_stops_before_submission(self):
        self.append("SFM_FILTER_DENSITY=yes")
        result = self.run_pipeline(slurm=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SFM_FILTER_DENSITY", result.stderr)
        self.assertFalse(self.jobs.exists())

    def test_changed_images_or_mask_policy_refuse_reuse(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        (self.images / "root.jpg").write_bytes(b"changed")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("choisir un nouvel OUTPUT_DIR", result.stdout + result.stderr)

    def interrupted_workspace(self):
        from PIL import Image

        for path in self.images.rglob("*.jpg"):
            Image.new("RGB", (2, 2)).save(path)
        # Run the real pipeline until it fails after masks and SfM markers are written,
        # then keep only the state an interrupted run leaves behind.
        self.env["TEST_FAIL_TOOL"] = "colmap_split_blocks.py"
        self.assertNotEqual(self.run_pipeline("--phase", "prepare").returncode, 0)
        self.env.pop("TEST_FAIL_TOOL")
        self.events.unlink(missing_ok=True)
        (self.output / "inputs.json").unlink(missing_ok=True)
        masks = self.output / "train_masks_ternary"
        sparse = self.output / "sfm/sparse/0"
        shutil.rmtree(sparse)
        sparse.mkdir(parents=True)
        for name in ("cameras.bin", "images.bin", "points3D.bin"):
            (sparse / name).write_bytes(b"interrupted")
        return masks, sparse

    def test_partial_workspace_remains_refused_by_default(self):
        (self.output / "sfm").mkdir(parents=True)
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Workspace sans inputs.json", result.stdout + result.stderr)

    def test_verified_resume_reuses_masks_and_restarts_incomplete_sfm_slurm(self):
        self.interrupted_workspace()
        self.append("PIPELINE_RESUME=true")
        self.assert_ok(self.run_pipeline("--wait", slurm=True))
        commands = self.commands()
        self.assertFalse(any(cmd[0] == "generate_masks.py" for cmd in commands))
        self.assertEqual(sum(cmd[:2] == ["spirula", "sfm"] for cmd in commands), 1)
        self.assertTrue((self.output / "scene.splat").is_file())
        self.assertTrue((self.output / "inputs.json").is_file())
        adopted_masks = json.loads((self.output / "train_masks_ternary/masks.json").read_text())
        self.assertEqual(adopted_masks["status"], "complete")
        before = len(commands)
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertFalse(any(cmd[:2] == ["spirula", "sfm"]
                             for cmd in self.commands()[before:]))

    def test_resume_rejects_missing_or_invalid_masks_before_sfm(self):
        from PIL import Image

        masks, _ = self.interrupted_workspace()
        self.append("PIPELINE_RESUME=true")
        mask = masks / "root.jpg.png"
        for data in ("missing", "corrupt", "size", "nonbinary", "color"):
            with self.subTest(data=data):
                if data == "missing":
                    mask.unlink()
                elif data == "corrupt":
                    mask.write_bytes(b"invalid")
                elif data == "size":
                    Image.new("L", (3, 2), 255).save(mask)
                elif data == "nonbinary":
                    Image.new("L", (2, 2), 127).save(mask)
                else:
                    Image.new("RGB", (2, 2), (255, 255, 255)).save(mask)
                result = self.run_pipeline("--phase", "prepare")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.events.exists())

    def test_resume_does_not_override_known_image_or_policy_changes(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.append("PIPELINE_RESUME=true")
        self.append("SFM_MIN_TRI_ANGLE=4")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("choisir un nouvel OUTPUT_DIR", result.stdout + result.stderr)
        self.assertIn("PIPELINE_RESUME=true", result.stdout + result.stderr)
        self.assertIn("settings.SFM_MIN_TRI_ANGLE : enregistré='6' ; actuel='4'",
                      result.stdout + result.stderr)
        self.assertIn(str(self.output / "inputs.json"), result.stdout + result.stderr)

    def test_resume_rejects_changed_images(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.append("PIPELINE_RESUME=true")
        (self.images / "root.jpg").write_bytes(b"changed")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("choisir un nouvel OUTPUT_DIR", result.stdout + result.stderr)
        self.assertIn("images.root.jpg.size", result.stdout + result.stderr)
        self.assertIn("images.root.jpg.sha256", result.stdout + result.stderr)

    def test_partition_changes_keep_global_sfm_masks_and_georeferencing(self):
        gpx = self.root / "trace.gpx"
        gpx.write_text("<gpx/>")
        self.append(f'PIPELINE_RESUME=true\nSPLIT_NUM_BLOCKS=2\nGEOREF_GPX_FILE="{gpx}"\nGEOREF_VIEW_PREFIX=h00')
        self.assert_ok(self.run_pipeline())
        retained = [
            self.output / "sfm/sparse/0/points3D.bin",
            self.output / "georef/0/points3D.bin",
            self.output / "train_masks_ternary/root.jpg.png",
        ]
        stamps = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in retained}
        # Simulate the old workspace signature which included partition settings.
        marker = self.output / "inputs.json"
        record = json.loads(marker.read_text())
        record["settings"].update(SPLIT_NUM_BLOCKS="2", SPLIT_OVERLAP_MAX_FRACTION="0.10")
        marker.write_text(json.dumps(record))
        self.events.unlink()
        self.append("SPLIT_NUM_BLOCKS=1")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        commands = self.commands()
        self.assertFalse(any(command[:2] == ["spirula", "sfm"] for command in commands))
        self.assertFalse(any(command[0] == "generate_masks.py" for command in commands))
        self.assertFalse(any(command[0] == "gpx_to_positions.py" for command in commands))
        for path, state in stamps.items():
            self.assertEqual((path.stat().st_mtime_ns, path.read_bytes()), state)
        manifest = self.output / "blocks/manifest.json"
        self.assertEqual(len(json.loads(manifest.read_text())["blocks"]), 1)
        backup = next((self.output / "partition-backups").iterdir())
        self.assertTrue((backup / "blocks/block_001/cameras.bin").is_file())
        self.assertTrue((backup / "gs/block_000/splats").is_dir())
        self.assertTrue((backup / "scene.splat").is_file())
        self.assertFalse((self.output / "gs").exists())
        self.assertFalse(any(key.startswith("SPLIT_") for key in
                             json.loads(marker.read_text())["settings"]))
        self.events.unlink()
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertFalse(self.events.exists())

    def test_partition_overlap_change_requires_prepare_before_training(self):
        self.append("PIPELINE_RESUME=true\nSPLIT_NUM_BLOCKS=2")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.events.unlink()
        self.append("SPLIT_OVERLAP_MAX_FRACTION=0.2")
        refused = self.run_pipeline("--phase", "train-block", "--block", "0")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("relancer --phase prepare", refused.stdout + refused.stderr)
        self.assertFalse(self.events.exists())
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertFalse(any(command[:2] == ["spirula", "sfm"] for command in self.commands()))
        self.assertTrue(any(command[0] == "colmap_split_blocks.py" for command in self.commands()))

    def test_interrupted_partition_is_rebuilt_from_existing_sfm(self):
        self.append("PIPELINE_RESUME=true")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        (self.output / "blocks/block_000/cameras.bin").unlink()
        self.events.unlink()
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertFalse(any(command[:2] == ["spirula", "sfm"] for command in self.commands()))
        self.assertTrue((self.output / "blocks/block_000/cameras.bin").is_file())
        (self.output / "blocks/manifest.json").write_text('{"blocks":')
        self.events.unlink()
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertFalse(any(command[:2] == ["spirula", "sfm"] for command in self.commands()))

    def test_interrupted_sfm_preserves_feature_cache_and_archives_invalid_sparse(self):
        _, sparse = self.interrupted_workspace()
        cache = sparse.parents[1] / "features.cache"
        cache.write_bytes(b"keep")
        self.append("PIPELINE_RESUME=true")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertEqual(cache.read_bytes(), b"keep")
        backup = next(sparse.parent.glob("0-interrupted-*"))
        self.assertEqual((backup / "points3D.bin").read_bytes(), b"interrupted")
        sfm = next(command for command in self.commands() if command[:2] == ["spirula", "sfm"])
        self.assertEqual(sfm[sfm.index("--reuse-matches") + 1], "auto")

    def test_interrupted_georeferencing_restarts_without_reconstructing_sfm(self):
        gpx = self.root / "trace.gpx"
        gpx.write_text("<gpx/>")
        self.append(f'PIPELINE_RESUME=true\nGEOREF_GPX_FILE="{gpx}"\nGEOREF_VIEW_PREFIX=h00')
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        (self.output / "georef/0/points3D.bin").unlink()
        self.events.unlink()
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertFalse(any(command[:2] == ["spirula", "sfm"] for command in self.commands()))
        self.assertTrue((self.output / "georef/0/points3D.bin").is_file())

    def test_resume_reclaims_empty_legacy_stage_locks(self):
        self.append("PIPELINE_RESUME=true")
        self.output.mkdir()
        (self.output / ".all-all.lock").mkdir()
        (self.output / ".colmap.lock").mkdir()
        result = self.run_pipeline()
        self.assert_ok(result)
        self.assertIn("Verrou abandonné récupéré", result.stdout)
        self.assertFalse((self.output / ".all-all.lock").exists())
        self.assertFalse((self.output / ".colmap.lock").exists())

    def test_remove_locks_requires_resume_before_touching_outputs(self):
        self.append("REMOVE_LOCKS=true\nPIPELINE_RESUME=false")
        result = self.run_pipeline()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("REMOVE_LOCKS=true exige PIPELINE_RESUME=true", result.stderr)
        self.assertFalse(self.output.exists())

    def test_resume_uses_latest_complete_training_checkpoint(self):
        self.append("PIPELINE_RESUME=true\nSPLIT_NUM_BLOCKS=1")
        self.env["TEST_FAIL_BLOCK"] = "block_000"
        self.assertNotEqual(self.run_pipeline().returncode, 0)
        self.env.pop("TEST_FAIL_BLOCK")
        block = self.output / "gs/block_000"
        splats = block / "splats" / "chkpt"
        checkpoint = splats / "step-000001000.ckpt"
        checkpoint.mkdir(parents=True)
        (splats / "config.json").write_text("{}")
        with tarfile.open(checkpoint / "state.tar", "w") as archive:
            for name, content in (("state.json", b'{"full_resume":1}'),
                                  ("world.means.npy", b"world")):
                member = tarfile.TarInfo(name)
                member.size = len(content)
                archive.addfile(member, io.BytesIO(content))
        interrupted = splats / "step-000002000.ckpt"
        interrupted.mkdir()
        (interrupted / "state.tar").write_bytes(b"partial")
        (block / ".training_lock").mkdir()
        self.events.unlink()
        self.assert_ok(self.run_pipeline())
        train = next(command for command in self.commands() if command[:2] == ["spirula", "train"])
        self.assertEqual(train[train.index("--resume") + 1], str(checkpoint))
        self.assertFalse(any(command[:2] == ["spirula", "sfm"] for command in self.commands()))
        self.assertTrue((checkpoint / "state.tar").is_file())
        self.assertTrue((self.output / "scene.splat").is_file())

    def test_resume_restarts_only_uncheckpointed_block_and_preserves_partial_artifacts(self):
        self.append("PIPELINE_RESUME=true\nSPLIT_NUM_BLOCKS=1")
        self.env["TEST_FAIL_BLOCK"] = "block_000"
        self.assertNotEqual(self.run_pipeline().returncode, 0)
        self.env.pop("TEST_FAIL_BLOCK")
        splats = self.output / "gs/block_000/splats"
        splats.mkdir()
        (splats / "partial.tmp").write_bytes(b"keep")
        self.events.unlink()
        self.assert_ok(self.run_pipeline())
        train = next(command for command in self.commands() if command[:2] == ["spirula", "train"])
        self.assertNotIn("--resume", train)
        self.assertFalse(any(command[:2] == ["spirula", "sfm"] for command in self.commands()))
        saved = next(splats.parent.glob("interrupted-*/splats/partial.tmp"))
        self.assertEqual(saved.read_bytes(), b"keep")

    def test_signature_diagnostics_report_added_and_removed_settings_without_adoption(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        marker = self.output / "inputs.json"
        previous = json.loads(marker.read_text())
        previous["settings"].pop("SFM_MIN_TRI_ANGLE")
        previous["settings"]["SFM_OLD_SETTING"] = "old"
        marker.write_text(json.dumps(previous))
        original = marker.read_bytes()
        self.append("PIPELINE_RESUME=true")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("settings.SFM_MIN_TRI_ANGLE : ajouté", result.stdout + result.stderr)
        self.assertIn("settings.SFM_OLD_SETTING : absent", result.stdout + result.stderr)
        self.assertEqual(marker.read_bytes(), original)
        self.assertFalse((self.output / "inputs.before_resume.json").exists())

    def test_resume_checks_new_sparse_before_splitting(self):
        self.interrupted_workspace()
        self.append("PIPELINE_RESUME=true")
        for kind in ("1", "tracks"):
            with self.subTest(kind=kind):
                self.env["TEST_INVALID_SPARSE"] = kind
                result = self.run_pipeline("--phase", "prepare")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Sparse absent ou incomplet", result.stdout + result.stderr)
                self.assertFalse((self.output / ".prepare_done").exists())
                self.assertFalse((self.output / "blocks").exists())

    def sfm_runs(self):
        return [command for command in self.commands() if command[:2] == ["spirula", "sfm"]]

    def test_camera_split_retries_sfm_with_one_camera_per_model(self):
        sys.path.insert(0, str(SOURCE.parents[1] / "tools/sfm/spirula"))
        from camera_split import model_dirs, read_image_names

        self.env["TEST_CAMERA_SPLIT"] = "1"
        self.append("SFM_CAMERA_SPLIT=true\nSFM_CAMERA_SPLIT_MIN_IMAGES=1")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        runs = self.sfm_runs()
        self.assertEqual(len(runs), 2)
        self.assertTrue(runs[1][3].endswith("sfm_cameras/images"))
        sfm = self.output / "sfm"
        self.assertEqual(read_image_names(sfm / "sparse/0/images.bin"),
                         ["root.jpg", "h00/photo.jpg", "h01/photo.jpg"])
        self.assertEqual(len(model_dirs(sfm / "sparse-before-camera-split")), 2)
        record = json.loads((sfm / "camera_split.json").read_text())
        self.assertEqual(record["group_images"], [2, 1])
        self.assertTrue((self.output / "blocks/manifest.json").is_file())
        self.append("PIPELINE_RESUME=true")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertEqual(len(self.sfm_runs()), 2)

    def test_camera_split_on_resume_archives_outputs_of_previous_sfm(self):
        self.env["TEST_CAMERA_SPLIT"] = "1"
        # The mocked SfM model has 2 images, below the default representative threshold of 30.
        self.append("SFM_PARTIAL_MIN_IMAGES=1")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertEqual(len(self.sfm_runs()), 1)
        self.append("PIPELINE_RESUME=true\nSFM_CAMERA_SPLIT=true\nSFM_CAMERA_SPLIT_MIN_IMAGES=1")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertEqual(len(self.sfm_runs()), 2)
        backups = list((self.output / "camera-split-backups").iterdir())
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / "blocks/manifest.json").is_file())
        self.assertTrue((self.output / "blocks/manifest.json").is_file())
        self.assertTrue((self.output / ".prepare_done").is_file())

    def test_sequential_video_pairing_and_camera_split_guard(self):
        self.append("SFM_SP_PAIRS=sequential\nSFM_CAMERA_SPLIT=false")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        run = self.sfm_runs()[0]
        self.assertEqual(run[run.index("--pairs") + 1], "sequential")
        self.assertEqual(run[run.index("--sequence") + 1], ".")
        self.assertNotIn("--data-type", run)

    def test_sequential_pairing_rejects_camera_split_before_work(self):
        self.append("SFM_SP_PAIRS=sequential\nSFM_CAMERA_SPLIT=true")
        result = self.run_pipeline("--validate-only")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SFM_SP_PAIRS=sequential exige SFM_CAMERA_SPLIT=false", result.stderr)
        self.assertFalse(self.events.exists())

    def test_resume_does_not_ignore_mask_policy_metadata(self):
        masks, _ = self.interrupted_workspace()
        (masks / "masks.json").write_text(json.dumps({
            "status": "complete", "settings": {"labels": ["sky", "cloud"]},
        }))
        self.append("PIPELINE_RESUME=true")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Labels de masques modifiés", result.stdout + result.stderr)
        self.assertFalse(self.events.exists())

    def test_resume_rejects_extra_workspace_images(self):
        self.interrupted_workspace()
        (self.output / "images/extra.jpg").symlink_to(self.images / "root.jpg")
        self.append("PIPELINE_RESUME=true")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Images inattendues", result.stdout + result.stderr)
        self.assertFalse((self.output / "inputs.json").exists())

    def test_resume_accepts_gps_xmp_sidecars(self):
        self.interrupted_workspace()
        (self.output / "images/root.jpg.xmp").write_text("<x:xmpmeta/>")
        self.append("PIPELINE_RESUME=true")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotIn("Images inattendues", result.stdout + result.stderr)

    def test_resume_migrates_additive_signature_before_downstream_steps(self):
        self.interrupted_workspace()
        self.append("PIPELINE_RESUME=true")
        # Obtain the current signature without allowing the mocked SfM to finish.
        self.env["TEST_FAIL_TOOL"] = "colmap_split_blocks.py"
        self.assertNotEqual(self.run_pipeline("--phase", "prepare").returncode, 0)
        self.env.pop("TEST_FAIL_TOOL")
        marker = self.output / "inputs.json"
        previous = json.loads(marker.read_text())
        previous["settings"].pop("SFM_MIN_TRI_ANGLE")
        marker.write_text(json.dumps(previous))
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertEqual(
            json.loads((self.output / "inputs.before_resume.json").read_text()), previous)
        self.assertIn("SFM_MIN_TRI_ANGLE", json.loads(marker.read_text())["settings"])

    def test_resume_refuses_unknown_provenance_after_downstream_steps(self):
        self.interrupted_workspace()
        (self.output / "blocks").mkdir()
        self.append("PIPELINE_RESUME=true")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("après recalage/découpage/entraînement", result.stdout + result.stderr)

    def test_invalid_resume_value_stops_before_submission(self):
        self.append("PIPELINE_RESUME=yes")
        result = self.run_pipeline(slurm=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PIPELINE_RESUME", result.stderr)
        self.assertFalse(self.jobs.exists())

    def test_changed_sfm_refuses_even_merge_only(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.append("SFM_MAX_IMAGE_SIZE=2048")
        result = self.run_pipeline("--phase", "merge")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("choisir un nouvel OUTPUT_DIR", result.stdout + result.stderr)

    def test_spirula_exposure_is_forwarded_and_backend_specific(self):
        self.append('SFM_SP_IMAGE_EXPOSURE="-1.5"')
        result = self.run_pipeline("--phase", "prepare")
        self.assert_ok(result)
        sfm = next(cmd for cmd in self.commands() if cmd[:2] == ["spirula", "sfm"])
        self.assertEqual(sfm[sfm.index("--image-exposure") + 1], "-1.5")

        before = len(self.commands())
        self.append('COLMAP_METHOD="colmap"')
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SFM_SP_IMAGE_EXPOSURE est propre", result.stdout + result.stderr)
        self.assertEqual(len(self.commands()), before)

    def test_prepare_images_switches_spirula_preparation(self):
        result = self.run_pipeline("--phase", "prepare")
        self.assert_ok(result)
        sfm = next(cmd for cmd in self.commands() if cmd[:2] == ["spirula", "sfm"])
        self.assertEqual(sfm[3], str(self.root / "output with spaces" / "images"))
        self.assertNotIn("[prepare]", result.stdout + result.stderr)

        before = len(self.commands())
        self.append(f'OUTPUT_DIR="{self.root / "prepared"}"\nSFM_PREPARE_IMAGES="true"')
        result = self.run_pipeline("--phase", "prepare")
        self.assert_ok(result)
        self.assertIn("[prepare]", result.stdout + result.stderr)
        sfm = next(cmd for cmd in self.commands()[before:] if cmd[:2] == ["spirula", "sfm"])
        self.assertTrue(sfm[3].endswith(os.path.join("sfm", "images")), sfm[3])

        before = len(self.commands())
        self.append('SFM_PREPARE_IMAGES="maybe"')
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SFM_PREPARE_IMAGES", result.stdout + result.stderr)
        self.assertEqual(len(self.commands()), before)

    def test_strict_geometry_defaults_and_overrides_local_and_slurm(self):
        variables = ("SFM_MAX_ERROR", "SFM_MIN_INLIERS", "SFM_MIN_TRI_ANGLE",
                     "SFM_SP_BA_LOSS", "SFM_SP_BA_LOSS_PARAM")
        flags = ("--max-error", "--min-inliers", "--min-tri-angle", "--ba-loss", "--ba-loss-param")
        for slurm, values in ((False, ("2", "30", "6", "huber", "2")),
                              (True, ("1.5", "50", "4", "cauchy", "1"))):
            with self.subTest(slurm=slurm):
                self.append(f'OUTPUT_DIR="{self.root / str(slurm)}"')
                if slurm:
                    self.append("\n".join(f'{key}="{value}"' for key, value in zip(variables, values)))
                before = len(self.commands()) if self.events.exists() else 0
                self.assert_ok(self.run_pipeline(*(["--wait"] if slurm else []), slurm=slurm))
                sfm = next(cmd for cmd in self.commands()[before:] if cmd[:2] == ["spirula", "sfm"])
                self.assertEqual(tuple(sfm[sfm.index(flag) + 1] for flag in flags), values)

    def test_hloc_accepts_spirula_defaults_without_sp_overrides(self):
        self.append('COLMAP_METHOD="hloc"\nHLOC_PAIRS="retrieval"\nHLOC_RETRIEVAL="netvlad"')
        result = self.run_pipeline("--phase", "prepare")
        output = result.stdout + result.stderr
        self.assertNotIn("ne s'appliquent qu'à COLMAP_METHOD=spirula", output)
        self.assertNotIn("ne s'applique qu'à COLMAP_METHOD=spirula", output)

    def test_geometry_change_refuses_reuse(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.append("SFM_MIN_TRI_ANGLE=4")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("choisir un nouvel OUTPUT_DIR", result.stdout + result.stderr)

    def test_invalid_geometry_stops_before_submission(self):
        self.append("SFM_MAX_ERROR=nan\nSFM_MIN_INLIERS=0\nSFM_MIN_TRI_ANGLE=91\n"
                    "SFM_SP_BA_LOSS=none\nSFM_SP_BA_LOSS_PARAM=-1")
        result = self.run_pipeline(slurm=True)
        self.assertNotEqual(result.returncode, 0)
        for name in ("SFM_MAX_ERROR", "SFM_MIN_INLIERS", "SFM_MIN_TRI_ANGLE",
                     "SFM_SP_BA_LOSS", "SFM_SP_BA_LOSS_PARAM"):
            self.assertIn(name, result.stderr)
        self.assertFalse(self.jobs.exists())

    def test_mask_policy_changes_refuse_workspace_reuse(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.append('TRAIN_MASKS_IGNORE_LABELS="person"')
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("choisir un nouvel OUTPUT_DIR", result.stdout + result.stderr)

    def test_masks_can_be_disabled_or_used_for_one_stage(self):
        for sfm, train in (("off", "off"), ("on", "off"), ("off", "on")):
            with self.subTest(sfm=sfm, train=train):
                output = self.root / f"masks-{sfm}-{train}"
                self.append(f'SFM_MASKS="{sfm}"\nTRAIN_MASKS="{train}"\nOUTPUT_DIR="{output}"')
                self.assert_ok(self.run_pipeline())
                self.assertTrue((output / "scene.splat").is_file())
                self.assertEqual((output / "train_masks_ternary").exists(), train == "on")
                self.assertEqual((output / "feature_masks").exists(), sfm == "on")
                self.assertEqual((output / "train_masks_ternary").exists(), train == "on" and sfm == "off")

    def test_prefixed_policies_are_independent_local_and_slurm(self):
        self.append('SFM_MASKS_LABELS="sky"\nSPIRULA_DEVICE="NVIDIA A40"\n'
                    'SFM_MASKS_CONFIDENCE=0.7\nSFM_MASKS_MAX_FRACTION=0.9\n'
                    'TRAIN_MASKS_IGNORE_LABELS="cloud"')
        for slurm in (False, True):
            with self.subTest(slurm=slurm):
                output = self.root / f"independent-{slurm}"
                self.append(f'OUTPUT_DIR="{output}"')
                before = len(self.commands()) if self.events.exists() else 0
                self.assert_ok(self.run_pipeline(*(["--wait"] if slurm else []), slurm=slurm))
                commands = self.commands()[before:]
                generated = [cmd for cmd in commands if cmd[0] == "generate_masks.py"]
                self.assertEqual(len(generated), 2)
                self.assertTrue((output / "feature_masks/masks.json").exists())
                self.assertTrue((output / "train_masks_ternary/masks.json").exists())
                sfm = next(cmd for cmd in commands if cmd[:2] == ["spirula", "sfm"])
                self.assertEqual(sfm[sfm.index("--masks") + 1], str(output / "feature_masks"))
                self.assertTrue((output / "scene.splat").is_file())

    def test_identical_prefixed_policies_share_one_generation(self):
        self.append('SFM_MASKS_LABELS=""\n'
                    'SPIRULA_DEVICE="NVIDIA A40"')
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        generated = [cmd for cmd in self.commands() if cmd[0] == "generate_masks.py"]
        outputs = sorted(Path(cmd[cmd.index("--output") + 1]).name for cmd in generated)
        self.assertEqual(outputs, ["feature_masks", "train_masks_empty"])
        self.assertTrue((self.output / "train_masks_ternary/masks.json").exists())

    def test_external_mask_changes_identify_file_and_metadata_or_content(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        source_masks = self.output / "feature_masks"
        self.output = self.root / "external-mask-diagnostics"
        self.append(
            f'OUTPUT_DIR="{self.output}"\n'
            f'SFM_MASKS_DIR="{source_masks}"'
        )
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        (self.output / "sparse_clean").mkdir()
        mask = source_masks / "root.jpg.png"
        original = mask.stat()
        os.utime(mask, ns=(original.st_atime_ns, original.st_mtime_ns + 1000000000))
        self.append("PIPELINE_RESUME=true")
        result = self.run_pipeline("--phase", "merge")
        self.assertNotIn("external_mask_stamps.root.jpg.mtime_ns", result.stdout + result.stderr)
        self.assertNotIn("root.jpg.sha256", result.stdout + result.stderr)
        Image.new("L", (2, 2), 0).save(mask)
        result = self.run_pipeline("--phase", "merge")
        self.assertNotIn("Images ou paramètres SfM/masques/GPX modifiés", result.stdout + result.stderr)
        self.assertIn("Splat brut absent", result.stdout + result.stderr)

    def test_external_masks_are_reused_for_new_sfm_workspace(self):
        self.append('SFM_MASKS_LABELS="sky"\nTRAIN_MASKS_EMPTY_LABELS="sky"')
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        source_masks = self.output / "feature_masks"
        new_output = self.root / "new-sfm-output"
        self.append(
            f'OUTPUT_DIR="{new_output}"\n'
            f'SFM_MASKS_DIR="{source_masks}"\n'
            'NUM_CPUS="8"'
        )
        before = len(self.commands())
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        commands = self.commands()[before:]
        self.assertFalse(any(command[0] == "generate_masks.py" and
                             command[command.index("--output") + 1].endswith("feature_masks")
                             for command in commands))
        self.assertTrue((new_output / "feature_masks").is_dir())
        self.assertFalse((new_output / "feature_masks").is_symlink())
        self.assertTrue(any((new_output / "feature_masks").iterdir()))
        sfm = next(command for command in commands if command[:2] == ["spirula", "sfm"])
        self.assertEqual(sfm[sfm.index("--masks") + 1], str(new_output / "feature_masks"))
        self.assertEqual(sfm[sfm.index("--threads") + 1], "8")

    def test_segmentation_backend_reuses_panoramax_variables(self):
        model = self.root / "transformers-model"
        model.mkdir()
        self.append(f'TRAIN_MASKS_BACKEND=segmentation\nTRAIN_MASKS_MODEL="{model}"\n'
                    f'TRAIN_MASKS_PYTHON="{self.bin / "python"}"\nTRAIN_MASKS_DEVICE=cpu')
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        generated = [cmd for cmd in self.commands() if cmd[0] == "generate_masks.py"]
        outputs = sorted(Path(cmd[cmd.index("--output") + 1]).name for cmd in generated)
        self.assertEqual(outputs, ["feature_masks", "train_masks_empty"])
        self.assertTrue(all("segmentation" in cmd for cmd in generated))

    def test_legacy_unprefixed_config_is_rejected_before_submission(self):
        self.append('MASKS_LABELS="sky"')
        result = self.run_pipeline(slurm=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SFM_MASKS_LABELS / TRAIN_MASKS_LABELS", result.stderr)
        self.assertFalse(self.jobs.exists())

    def test_invalid_prefixed_policy_is_rejected_before_submission(self):
        self.append('SFM_MASKS_CONFIDENCE=1.5')
        result = self.run_pipeline(slurm=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("SFM_MASKS_CONFIDENCE", result.stderr)
        self.assertFalse(self.jobs.exists())

    def test_sfm_only_policy_does_not_require_a_training_model(self):
        self.append(f'TRAIN_MASKS=off\nTRAIN_MASKS_SPIRULA_MODEL=""\n'
                    f'SFM_MASKS_SPIRULA_MODEL="{self.model}"\n'
                    'SFM_MASKS_LABELS=sky\nSPIRULA_DEVICE="NVIDIA A40"')
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        generated = [cmd for cmd in self.commands() if cmd[0] == "generate_masks.py"]
        self.assertEqual(len(generated), 1)
        self.assertTrue((self.output / "feature_masks/masks.json").exists())

    def test_training_policy_change_does_not_block_merge(self):
        self.append('SFM_MASKS_LABELS=sky')
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.append('TRAIN_MASKS_CONFIDENCE=0.8')
        result = self.run_pipeline("--phase", "merge")
        self.assertNotIn("Images ou paramètres SfM/masques/GPX modifiés", result.stdout + result.stderr)
        self.assertIn("Splat brut absent", result.stdout + result.stderr)

    def test_missing_block_prevents_fusion(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assert_ok(self.run_pipeline("--phase", "train-block", "--block", "0"))
        result = self.run_pipeline("--phase", "merge")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Splat brut absent", result.stdout + result.stderr)
        self.assertFalse(any(cmd[0] == "merge_splats.py" for cmd in self.commands()))

    def test_validation_and_no_images(self):
        self.append("TRAIN_SP_CAP_MAX=0")
        result = self.run_pipeline(slurm=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("TRAIN_SP_CAP_MAX", result.stderr)
        self.assertFalse(self.jobs.exists())
        self.append(f'TRAIN_SP_CAP_MAX={TRAIN_SP_CAP_MAX}\nOUTPUT_DIR="{self.images / "output"}"')
        result = self.run_pipeline()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("extérieur", result.stderr)

    def test_empty_top_level_is_an_error(self):
        (self.images / "root.jpg").unlink()
        self.append("SFM_IMAGES_RECURSIVE=false")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Aucune image", result.stdout + result.stderr)

    def test_failing_merge_leaves_no_final_splat(self):
        self.env["TEST_FAIL_TOOL"] = "merge_splats.py"
        result = self.run_pipeline()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.output / "scene.splat").exists())

    def configure_video_launcher(self):
        video = self.root / "source video.MOV"
        video.write_bytes(b"video")
        frames = self.root / "extracted frames"
        self.append(f'VIDEO="{video}"\nNUM_FRAMES=900\nSFM_IMAGES_DIR="{frames}"')
        self.env["TEST_VIDEO_SOURCE_IMAGES"] = str(self.images)
        wrapper = self.bin / "python"
        wrapper.write_text(wrapper.read_text().replace(
            "if name not in known:",
            '''if name == "prepare_video_frames.py":
    with open(os.environ["TEST_EVENTS"], "a") as log:
        log.write(json.dumps([name, *args[1:]]) + "\\n")
    assert get("--num-frames") == "900"
    assert Path(get("--video")).is_file()
    if os.environ.get("TEST_FAIL_TOOL") == name:
        sys.exit(7)
    shutil.copytree(os.environ["TEST_VIDEO_SOURCE_IMAGES"], get("--out"), dirs_exist_ok=True)
    sys.exit(0)
if name not in known:'''))
        return SOURCE.parents[1] / "scripts/launch_videos_to_3dgs.sh", frames

    def test_slurm_video_extracts_before_launching_images(self):
        launcher, frames = self.configure_video_launcher()
        result = subprocess.run(["bash", str(launcher), str(self.config), "--slurm", "--wait"],
                                env=self.env, cwd=self.root, capture_output=True, text=True, timeout=40)
        self.assert_ok(result)
        jobs = json.loads(self.jobs.read_text())
        self.assertEqual(len(jobs), 4)
        self.assertIn("--wait", jobs[0])
        self.assertIn("--gres=none", jobs[0])
        self.assertIn("--job-name=video-frames", jobs[0])
        self.assertIn("--job-name=images-prepare", jobs[1])
        self.assertEqual(jobs[1][-1], str(frames))
        self.assertEqual(self.commands()[0][0], "prepare_video_frames.py")
        self.assertEqual((self.output / "scene.splat").read_bytes(), b"merged")

    def test_slurm_failed_video_extraction_does_not_launch_images(self):
        launcher, _ = self.configure_video_launcher()
        self.env["TEST_FAIL_TOOL"] = "prepare_video_frames.py"
        result = subprocess.run(["bash", str(launcher), str(self.config), "--slurm"],
                                env=self.env, cwd=self.root, capture_output=True, text=True, timeout=40)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(json.loads(self.jobs.read_text())), 1)
        self.assertEqual([command[0] for command in self.commands()], ["prepare_video_frames.py"])

    def test_video_wait_requires_slurm(self):
        launcher, _ = self.configure_video_launcher()
        result = subprocess.run(["bash", str(launcher), str(self.config), "--wait"],
                                env=self.env, cwd=self.root, capture_output=True, text=True, timeout=40)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--slurm", result.stderr)
        self.assertFalse(self.jobs.exists())

    def test_video_resize_and_frames_dir_reach_local_extraction(self):
        launcher, _ = self.configure_video_launcher()
        custom = self.root / "custom-frames"
        result = subprocess.run(["bash", str(launcher), str(self.config), "--width", "640",
                                 "--height", "360", "--frames-dir", str(custom)],
                                env=self.env, cwd=self.root, capture_output=True, text=True, timeout=40)
        self.assert_ok(result)
        extraction = self.commands()[0]
        self.assertEqual(extraction[extraction.index("--width") + 1], "640")
        self.assertEqual(extraction[extraction.index("--height") + 1], "360")
        self.assertEqual(extraction[extraction.index("--out") + 1], str(custom))

    def test_video_resize_requires_width_and_height_together(self):
        launcher, _ = self.configure_video_launcher()
        result = subprocess.run(["bash", str(launcher), str(self.config), "--width", "640"],
                                env=self.env, cwd=self.root, capture_output=True, text=True, timeout=40)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ensemble", result.stderr)

    def test_slurm_video_resize_and_frames_dir_reach_extraction_job(self):
        launcher, _ = self.configure_video_launcher()
        custom = self.root / "custom-frames"
        result = subprocess.run(["bash", str(launcher), str(self.config), "--slurm", "--width", "640",
                                 "--height", "360", "--frames-dir", str(custom)],
                                env=self.env, cwd=self.root, capture_output=True, text=True, timeout=40)
        self.assert_ok(result)
        extraction = self.commands()[0]
        self.assertEqual(extraction[extraction.index("--width") + 1], "640")
        self.assertEqual(extraction[extraction.index("--height") + 1], "360")
        self.assertEqual(extraction[extraction.index("--out") + 1], str(custom))

    def test_slurm_runs_same_config_and_array_then_merges(self):
        self.assert_ok(self.run_pipeline("--wait", slurm=True))
        prepare, train, merge = json.loads(self.jobs.read_text())
        self.assertIn("--gres=gpu:1", prepare)
        self.assertIn("--array=0-3%2", train)
        self.assertIn("--dependency=afterok:100", train)
        self.assertIn("--dependency=afterok:101", merge)
        self.assertIn("--gres=none", merge)
        for job in (prepare, train, merge):
            self.assertEqual(job[-3], str(self.config))
            self.assertEqual(job[-1], str(self.images))
        self.assertEqual((self.output / "scene.splat").read_bytes(), b"merged")
        self.assertEqual([cmd[0] for cmd in self.commands()][-1:], ["merge_splats.py"])

    def test_slurm_prepare_only_stops_after_sfm_and_split(self):
        self.assert_ok(self.run_pipeline("--prepare-only", "--wait", slurm=True))
        jobs = json.loads(self.jobs.read_text())
        self.assertEqual(len(jobs), 1)
        flags = dict(arg[2:].split("=", 1) for arg in jobs[0]
                     if arg.startswith("--") and "=" in arg)
        self.assertEqual(flags["job-name"], "images-prepare")
        self.assertFalse(any(command[:2] == ["spirula", "train"] for command in self.commands()))
        self.assertFalse(any(command[0] == "merge_splats.py" for command in self.commands()))

    def test_slurm_parallelizes_distinct_mask_policies_on_separate_gpus(self):
        self.append('SFM_MASKS_LABELS="sky"\nTRAIN_MASKS_IGNORE_LABELS="cloud"')
        self.assert_ok(self.run_pipeline("--wait", slurm=True))
        jobs = json.loads(self.jobs.read_text())
        self.assertEqual(len(jobs), 6)
        flags = [
            dict(arg[2:].split("=", 1) for arg in job
                 if arg.startswith("--") and "=" in arg)
            for job in jobs
        ]
        self.assertEqual(flags[0]["gres"], "none")
        self.assertEqual(flags[0]["job-name"], "images-mask-setup")
        self.assertEqual(flags[1]["gres"], "gpu:1")
        self.assertEqual(flags[1]["dependency"], "afterok:100")
        self.assertEqual(flags[1]["job-name"], "images-mask-sfm")
        self.assertEqual(flags[2]["gres"], "gpu:1")
        self.assertEqual(flags[2]["dependency"], "afterok:100")
        self.assertEqual(flags[2]["job-name"], "images-mask-train")
        self.assertEqual(flags[3]["dependency"], "afterok:101:102")
        self.assertEqual(flags[3]["job-name"], "images-prepare")
        commands = self.commands()
        mask_generators = [
            command for command in commands
            if command[0] == "generate_masks.py"
        ]
        self.assertEqual(len(mask_generators), 2)

    def test_slurm_mask_failure_blocks_sfm_and_training(self):
        self.append('SFM_MASKS_LABELS="sky"\nTRAIN_MASKS_IGNORE_LABELS="cloud"')
        self.env["TEST_FAIL_TOOL"] = "generate_masks.py"
        result = self.run_pipeline("--wait", slurm=True)
        self.assertNotEqual(result.returncode, 0)
        commands = self.commands()
        self.assertFalse(any(command[:2] == ["spirula", "sfm"] for command in commands))
        self.assertFalse(any(command[:2] == ["spirula", "train"] for command in commands))
        self.assertFalse((self.output / "scene.splat").exists())

    def test_slurm_failure_prevents_merge_and_is_reported(self):
        self.env["TEST_FAIL_BLOCK"] = "block_001"
        result = self.run_pipeline("--wait", slurm=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.output / "scene.splat").exists())
        self.assertTrue(Path(str(self.jobs) + ".cancelled").exists())
        self.assertFalse(any(cmd[0] == "merge_splats.py" for cmd in self.commands()))

    def test_submission_failure_cancels_previous_jobs(self):
        self.env["TEST_SUBMIT_FAIL_AT"] = "2"
        result = self.run_pipeline(slurm=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(Path(str(self.jobs) + ".cancelled").read_text().strip(), "100")

    def enable_gpx(self):
        gpx = self.root / "track.gpx"
        gpx.write_text("<gpx/>")
        self.append(f'GEOREF_GPX_FILE="{gpx}"\nGEOREF_VIEW_PREFIX="h00"')
        return gpx

    def test_optional_gpx_local_and_slurm_reference_and_order(self):
        self.enable_gpx()
        for slurm in (False, True):
            with self.subTest(slurm=slurm):
                output = self.root / f"gpx-{slurm}"
                self.append(f'OUTPUT_DIR="{output}"')
                before = len(self.commands()) if self.events.exists() else 0
                self.assert_ok(self.run_pipeline(*(["--wait"] if slurm else []), slurm=slurm))
                commands = self.commands()[before:]
                stages = [cmd[0] for cmd in commands]
                georef = stages.index("gpx_to_positions.py")
                split = stages.index("colmap_split_blocks.py")
                self.assertLess(georef, split)
                self.assertTrue(any(cmd[:2] == ["spirula", "sfm"] for cmd in commands[:georef]))
                self.assertTrue((output / "georef/source.gpx").exists())
                reference = json.loads((output / "scene.georef.json").read_text())
                self.assertEqual(reference["output_reference"]["axes"], ["East", "North", "Up"])
                self.assertEqual(reference["splat"], "scene.splat")
                self.assertTrue((output / "sfm/sparse/0/points3D.bin").exists())

    def test_gpx_reuse_and_content_change_guard(self):
        gpx = self.enable_gpx()
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertEqual(sum(cmd[0] == "gpx_to_positions.py" for cmd in self.commands()), 1)
        gpx.write_text("<gpx>changed</gpx>")
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("choisir un nouvel OUTPUT_DIR", result.stdout + result.stderr)

    def test_adding_gpx_to_prepared_workspace_is_refused(self):
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.enable_gpx()
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("choisir un nouvel OUTPUT_DIR", result.stdout + result.stderr)

    def test_uncertain_gpx_requires_explicit_acceptance_before_splitting(self):
        self.enable_gpx()
        self.env["TEST_GEOREF_AMBIGUOUS"] = "1"
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ambigu", result.stdout + result.stderr)
        self.assertFalse((self.output / "blocks").exists())
        self.append("GEOREF_ALLOW_UNCERTAIN=true")
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.assertTrue((self.output / "blocks/manifest.json").exists())
        self.assertEqual(sum(cmd[0] == "gpx_to_positions.py" for cmd in self.commands()), 2)

    def test_high_gpx_residual_is_rejected(self):
        self.enable_gpx()
        self.env["TEST_GEOREF_ERROR"] = "0.2"
        result = self.run_pipeline("--phase", "prepare")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("erreur normalisée", result.stdout + result.stderr)
        self.assertFalse((self.output / ".prepare_done").exists())

    def test_missing_gpx_rejected_before_submission(self):
        self.append('GEOREF_GPX_FILE="/missing/trace.gpx"')
        result = self.run_pipeline(slurm=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("GEOREF_GPX_FILE", result.stderr)
        self.assertFalse(self.jobs.exists())

    def test_removing_gpx_from_prepared_workspace_is_refused(self):
        self.enable_gpx()
        self.assert_ok(self.run_pipeline("--phase", "prepare"))
        self.append('GEOREF_GPX_FILE=""')
        result = self.run_pipeline("--phase", "merge")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("choisir un nouvel OUTPUT_DIR", result.stdout + result.stderr)

    def test_gpx_failure_stops_before_partition_and_training(self):
        self.enable_gpx()
        self.env["TEST_FAIL_TOOL"] = "gpx_to_positions.py"
        result = self.run_pipeline()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Étape géoréférencement", result.stdout + result.stderr)
        self.assertFalse((self.output / "blocks").exists())
        self.assertFalse(any(cmd[:2] == ["spirula", "train"] for cmd in self.commands()))


if __name__ == "__main__":
    unittest.main()
