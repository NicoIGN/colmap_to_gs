from argparse import Namespace
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/masks/backends"))
import generate_masks as gm

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


class FakeSegmenter:
    """Top quarter of the upright image is 'sky' (id 2), with probability 0.9."""

    id2label = {0: "wall", 1: "person", 2: "sky", 3: "car"}

    def __init__(self):
        self.calls = 0

    def prediction(self, image, label_ids):
        self.calls += 1
        probability = np.zeros((image.height, image.width), np.float32)
        label_map = np.zeros((image.height, image.width), np.uint16)
        probability[: image.height // 4] = 0.9
        label_map[: image.height // 4] = 2
        if 3 in label_ids:
            probability[-2:] = 0.95
            label_map[-2:] = 3
        return probability, label_map


class PureFunctionsTest(unittest.TestCase):
    def test_image_mask_normalizes_nonzero_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mask.png"
            for mode, pixels in (
                ("L", np.array([[0, 1, 128, 255]], dtype=np.uint8)),
                ("I;16", np.array([[0, 1, 256, 65535]], dtype=np.uint16)),
                ("1", np.array([[False, True, True, True]])),
                ("RGB", np.array([[[0, 0, 0], [0, 0, 1], [1, 0, 0], [0, 1, 0]]], dtype=np.uint8)),
                ("LA", np.array([[[0, 255], [1, 255], [128, 255], [255, 255]]], dtype=np.uint8)),
            ):
                with self.subTest(mode=mode):
                    Image.fromarray(pixels).convert(mode).save(path)
                    mask, _ = gm.load_image_mask(path)
                    np.testing.assert_array_equal(mask, [[0, 255, 255, 255]])
                    self.assertEqual(mask.dtype, np.uint8)

    def test_parse_labels_dedupes_and_normalizes(self):
        self.assertEqual(gm.parse_labels(" sky, Person ,sky,traffic   light,"),
                         ["sky", "Person", "traffic light"])
        with self.assertRaises(ValueError):
            gm.parse_labels(" , ")

    def test_resolve_label_ids_case_insensitive_and_numeric(self):
        labels = {0: "Sky", 1: "Person", 2: "Car"}
        self.assertEqual(gm.resolve_label_ids(labels, ["sky", "2"]), [0, 2])
        with self.assertRaisesRegex(ValueError, "nuage"):
            gm.resolve_label_ids(labels, ["nuage"])
        with self.assertRaisesRegex(ValueError, "proches : sky"):
            gm.resolve_label_ids(labels, ["skyy"])

    def test_keep_mask_threshold_and_dilation(self):
        probability = np.zeros((9, 9))
        probability[4, 4] = 0.6
        keep = gm.keep_mask(probability, 0.5, 0)
        self.assertEqual(keep.dtype, np.uint8)
        self.assertEqual(int((keep == 0).sum()), 1)
        self.assertEqual(int((gm.keep_mask(probability, 0.7, 0) == 0).sum()), 0)
        self.assertEqual(int((gm.keep_mask(probability, 0.5, 1) == 0).sum()), 5)
        self.assertEqual(gm.dilation_radius(300, 400, 0.01), 5)

    def test_black_border_mask_only_keeps_dark_regions_touching_edges(self):
        rgb = np.full((6, 6, 3), 200, np.uint8)
        rgb[:2, :] = 0
        rgb[3, 2:4] = 0
        black = gm.black_border_mask(rgb)
        self.assertEqual(int(black[:2].sum()), 12)
        self.assertFalse(black[3, 2:4].any())

    def test_spirula_keep_masks_black_border_of_panorama(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pano = root / "pano.jpg"
            frame = np.full((8, 16, 3), 200, np.uint8)
            frame[:2] = 0
            Image.fromarray(frame).save(pano, format="JPEG", quality=100)
            pano.write_bytes(pano.read_bytes() + b"<GPano:ProjectionType>equirectangular</GPano:ProjectionType>")
            mask = root / "mask.png"
            Image.new("L", (16, 8), 255).save(mask)
            keep, stats = gm.spirula_keep(pano, mask, 0.0, 1.0)
            self.assertEqual(stats["status"], "masked")
            self.assertTrue((keep[:2] == 0).all())
            self.assertTrue((keep[4:] == 255).all())

    def test_is_equirectangular_reads_gpano_xmp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pano.jpg"
            path.write_bytes(b"\xff\xd8 <GPano:ProjectionType>equirectangular</GPano:ProjectionType> \xff\xd9")
            self.assertTrue(gm.is_equirectangular(path))
            path.write_bytes(b"\xff\xd8 plain photo \xff\xd9")
            self.assertFalse(gm.is_equirectangular(path))


@unittest.skipIf(Image is None, "Pillow requis")
class ProgressTest(unittest.TestCase):
    def test_segmentation_and_reused_masks_report_progress_without_verbose(self):
        class Segmenter:
            id2label = {0: "wall", 1: "sky"}

            def prediction(self, image, label_ids):
                shape = (image.height, image.width)
                return np.ones(shape, np.float32), np.zeros(shape, np.int32)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            images, model = root / "images", root / "model"
            images.mkdir()
            model.mkdir()
            for name in ("a.jpg", "b.jpg"):
                Image.new("RGB", (8, 8)).save(images / name)
            args = Namespace(images=images, output=root / "feature_masks", model=model,
                             labels="sky", confidence=0.5, dilate_fraction=0,
                             max_masked_fraction=0.8, verbose=False)
            for generated, reused in ((2, 0), (0, 2)):
                output = io.StringIO()
                with redirect_stdout(output):
                    summary = gm.run(args, Segmenter())
                self.assertEqual((summary["generated"], summary["reused"]),
                                 (generated, reused))
                self.assertIn("feature_masks : 2 images", output.getvalue())
                self.assertRegex(output.getvalue(), r"Génération des masques .*2/2")
                self.assertNotIn("\r", output.getvalue())
            self.assertFalse((args.output / "tmp_labels").exists())


@unittest.skipIf(Image is None, "Pillow requis")
class RunTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        root = Path(self.temporary.name)
        self.images = root / "images"
        (self.images / "sub").mkdir(parents=True)
        self.model = root / "model"
        self.model.mkdir()
        (self.model / "config.json").write_text("{}")
        self.output = root / "masks"
        Image.new("RGB", (8, 16)).save(self.images / "a.jpg")
        Image.new("RGB", (8, 16)).save(self.images / "sub" / "b.png")
        (self.images / "notes.txt").write_text("x")

    def tearDown(self):
        self.temporary.cleanup()

    def args(self, **overrides):
        values = dict(images=self.images, output=self.output, model=self.model,
                      labels="sky", confidence=0.5, dilate_fraction=0.0,
                      max_masked_fraction=0.8, device="cpu", verbose=False)
        values.update(overrides)
        return Namespace(**values)

    def test_writes_spirula_masks_and_resumes(self):
        segmenter = FakeSegmenter()
        summary = gm.run(self.args(), segmenter)
        self.assertEqual(summary["images"], 2)
        mask = np.asarray(Image.open(self.output / "a.jpg.png"))
        self.assertEqual(mask.shape, (16, 8))
        self.assertTrue((mask[:4] == 0).all() and (mask[4:] == 255).all())
        self.assertTrue((self.output / "sub" / "b.png.png").is_file())
        report = json.loads((self.output / "masks.json").read_text())
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["settings"]["label_names"], ["sky"])

        summary = gm.run(self.args(), segmenter)
        self.assertEqual((summary["generated"], summary["reused"]), (0, 2))
        self.assertEqual(segmenter.calls, 2)

    def test_changed_labels_rebuild_everything(self):
        gm.run(self.args(), FakeSegmenter())
        stale = self.output / "stale.png"
        stale.write_bytes(b"x")
        summary = gm.run(self.args(labels="sky,car"), FakeSegmenter())
        self.assertEqual(summary["generated"], 2)
        self.assertFalse(stale.exists())
        mask = np.asarray(Image.open(self.output / "a.jpg.png"))
        self.assertTrue((mask[-2:] == 0).all())
        self.assertEqual(list(self.output.parent.glob(".masks.tmp-*")), [])

    def test_unknown_label_fails_before_writing(self):
        with self.assertRaisesRegex(ValueError, "Labels absents"):
            gm.run(self.args(labels="cloud"), FakeSegmenter())
        self.assertFalse(self.output.exists())

    def test_overmasked_image_is_kept_whole(self):
        summary = gm.run(self.args(max_masked_fraction=0.1), FakeSegmenter())
        self.assertEqual(summary["overmasked_kept"], 2)
        self.assertTrue((np.asarray(Image.open(self.output / "a.jpg.png")) == 255).all())

    def test_exif_rotation_mask_returns_to_raw_frame(self):
        for path in self.images.rglob("*.*"):
            path.unlink()
        image = Image.new("RGB", (16, 8))
        exif = image.getexif()
        exif[0x0112] = 6
        image.save(self.images / "r.jpg", exif=exif)
        summary = gm.run(self.args(), FakeSegmenter())
        self.assertEqual(summary["exif_rotated"], 1)
        mask = np.asarray(Image.open(self.output / "r.jpg.png"))
        self.assertEqual(mask.shape, (8, 16))
        # Orientation 6 turns the raw image clockwise: its left columns become the top.
        self.assertTrue((mask[:, :4] == 0).all() and (mask[:, 4:] == 255).all())

    def test_fixed_mask_is_raw_after_exif_and_invalidates_cache(self):
        for path in self.images.rglob("*.*"):
            path.unlink()
        image = Image.new("RGB", (16, 8))
        exif = image.getexif()
        exif[0x0112] = 6
        image.save(self.images / "r.jpg", exif=exif)
        fixed = self.images.parent / "fixed.png"
        mask = Image.new("L", (16, 8), 255)
        mask.paste(0, (12, 0, 16, 8))
        mask.save(fixed)
        segmenter = FakeSegmenter()
        gm.run(self.args(image_mask=fixed), segmenter)
        pixels = np.asarray(Image.open(self.output / "r.jpg.png"))
        self.assertTrue((pixels[:, :4] == 0).all())
        self.assertTrue((pixels[:, 4:12] == 255).all())
        self.assertTrue((pixels[:, 12:] == 0).all())
        gm.run(self.args(image_mask=fixed), segmenter)
        self.assertEqual(segmenter.calls, 1)
        Image.new("L", (16, 8), 255).save(fixed)
        gm.run(self.args(image_mask=fixed), segmenter)
        self.assertEqual(segmenter.calls, 2)
        pixels = np.asarray(Image.open(self.output / "r.jpg.png"))
        self.assertTrue((pixels[:, 12:] == 255).all())

    def test_refuses_unknown_existing_output(self):
        self.output.mkdir()
        (self.output / "x.png").write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "sans masks.json"):
            gm.run(self.args(), FakeSegmenter())


class ResolveSpirulaDeviceTest(unittest.TestCase):
    TABLE = (
        "[mvk-info] logs\n"
        "no  nom                                        type        VRAM     UUID                                   état\n"
        "0   NVIDIA A40                                 discrete      45.0 G uuid:a84efce6  ok\n"
        "1   llvmpipe (LLVM 20.1.2, 256 bits)           cpu          503.5 G uuid:6d65      ok\n"
    )

    def fake_binary(self, directory, table):
        path = Path(directory) / "spirula"
        path.write_text(f"#!/bin/sh\ncat <<'EOF'\n{table}EOF\n")
        path.chmod(0o755)
        return str(path)

    def test_auto_prefers_discrete_gpu_over_cpu(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = self.fake_binary(tmp, self.TABLE)
            self.assertEqual(gm.resolve_spirula_device(binary, "auto"), "0")

    def test_auto_falls_back_to_integrated_then_auto(self):
        integrated = self.TABLE.replace("discrete", "integrated").replace("NVIDIA A40", "Apple M2 Pro")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(gm.resolve_spirula_device(self.fake_binary(tmp, integrated), "auto"), "0")
            self.assertEqual(gm.resolve_spirula_device(self.fake_binary(tmp, "no nom\n"), "auto"), "auto")

    def test_explicit_device_is_kept(self):
        self.assertEqual(gm.resolve_spirula_device("/nonexistent", "NVIDIA"), "NVIDIA")


if __name__ == "__main__":
    unittest.main()
