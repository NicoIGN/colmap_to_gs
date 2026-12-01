import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pyproj import Transformer
from PIL import Image
from tools.prepare.prepare_images import file_sha256, filter_bbox, prepare


class BboxSelectionTest(unittest.TestCase):
    def test_prepare_links_only_selection_and_checks_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, output = root / "images", root / "output"
            source.mkdir()
            for name in ("in.jpg", "out.jpg", "unknown.jpg"):
                Image.new("RGB", (4, 4)).save(source / name)
            metric = root / "positions.txt"
            metric.write_text("# origin_lat 48\n# origin_lon 2\n# origin_alt 50\n"
                              "in.jpg 0 0 0\nout.jpg 1000 0 0\n", encoding="utf-8")
            x, y = Transformer.from_crs(4326, 2154, always_xy=True).transform(2, 48)
            env = dict(os.environ, SFM_IMAGES_DIR=str(source), OUTPUT_DIR=str(output),
                       SFM_IMAGES_RECURSIVE="false", SFM_MASKS="off", TRAIN_MASKS="off",
                       COLMAP_METHOD="spirula", SFM_SP_METRIC_POSITIONS=str(metric),
                       BBOX=f"{x-10},{y-10},{x+10},{y+10}", GEOREF_CRS="EPSG:2154",
                       BBOX_MARGIN="0", PIPELINE_RESUME="true")
            script = Path(__file__).resolve().parents[2] / "tools/prepare/prepare_images.py"
            first = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertTrue((output / "images/in.jpg").is_symlink())
            self.assertEqual([p.name for p in (output / "images").iterdir()], ["in.jpg"])
            self.assertIn("sans position utilisable", first.stderr)
            self.assertEqual(json.loads((output / "inputs.json").read_text())["bbox_selection"]["margin"], "0")
            with patch.dict(os.environ, env, clear=True), \
                    patch("tools.prepare.prepare_images.file_sha256", wraps=file_sha256) as hashed, \
                    patch("tools.prepare.prepare_images.Image.open", wraps=Image.open) as opened:
                prepare()
            self.assertEqual(
                [call.args[0].name for call in hashed.call_args_list
                 if call.args[0].suffix == ".jpg"],
                ["in.jpg"],
            )
            self.assertEqual([Path(call.args[0]).name for call in opened.call_args_list], ["in.jpg"])
            env["BBOX_MARGIN"] = "1"
            changed = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True)
            self.assertNotEqual(changed.returncode, 0)
            self.assertIn("bbox_selection", changed.stderr)

    def test_metric_positions_and_margin(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "positions.txt"
            path.write_text(
                "# origin_lat 48.878568493\n# origin_lon 2.340006728\n# origin_alt 48.907\n"
                "inside.jpg 0 0 0\nnear.jpg 15 0 0\nfar.jpg 200 0 0\n",
                encoding="utf-8",
            )
            x, y = Transformer.from_crs(4326, 2154, always_xy=True).transform(2.340006728, 48.878568493)
            bbox = f"{x-10},{y-10},{x+10},{y+10}"
            images = [[name, name] for name in ("inside.jpg", "near.jpg", "far.jpg", "unknown.jpg")]
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                result = filter_bbox(images, bbox, "2154", "10", str(path))
            self.assertEqual([image[0] for image in result], ["inside.jpg", "near.jpg"])
            self.assertIn("1 image(s) sans position", stderr.getvalue())

    def test_exif_selection_and_missing_positions(self):
        class FakeImage:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def getexif(self):
                class Exif:
                    def get_ifd(self, _):
                        return {1: "N", 2: (48, 0, 0), 3: "E", 4: (2, 0, 0)}
                return Exif()

        x, y = Transformer.from_crs(4326, 2154, always_xy=True).transform(2, 48)
        bbox = f"{x-1},{y-1},{x+1},{y+1}"
        with patch("tools.prepare.prepare_images.Image.open", side_effect=[FakeImage(), OSError("no image")]):
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                result = filter_bbox([["inside.jpg", "inside.jpg"], ["missing.jpg", "missing.jpg"]],
                                     bbox, "2154", "0", "")
        self.assertEqual([image[0] for image in result], ["inside.jpg"])
        self.assertIn("1 image(s) sans position", stderr.getvalue())

    def test_no_located_image_fails(self):
        with patch("tools.prepare.prepare_images.Image.open", side_effect=OSError("no image")):
            with self.assertRaisesRegex(ValueError, "Aucune image géolocalisée"):
                filter_bbox([["missing.jpg", "missing.jpg"]], "0,0,1,1", "2154", "0", "")


if __name__ == "__main__":
    unittest.main()
