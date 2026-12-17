import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/masks"))
import masks as prepare_masks


class MaskResumeTests(unittest.TestCase):
    def enterContext(self, cm):
        # unittest.TestCase.enterContext n'existe qu'à partir de Python 3.11 (macOS env : 3.10).
        value = cm.__enter__()
        self.addCleanup(cm.__exit__, None, None, None)
        return value

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.output = Path(self.temp.name)
        self.images = self.output / "images"
        self.images.mkdir()
        for name in ("a.jpg", "b.jpg"):
            Image.new("RGB", (2, 2)).save(self.images / name)
        self.masks = self.output / "train_masks"
        self.masks.mkdir()
        self.policy = dict(backend="spirula", model="/model", confidence=.5,
                           dilate=0., max_fraction=.8, labels=["sky"])
        self.enterContext(patch.dict(os.environ, OUTPUT_DIR=str(self.output), PIPELINE_RESUME="true"))
        self.enterContext(patch.object(prepare_masks, "policies", return_value={
            "SFM_MASKS": self.policy, "TRAIN_MASKS": self.policy,
        }))
        self.generate = self.enterContext(patch.object(prepare_masks, "generate",
                                                       side_effect=self.finish))

    def finish(self, settings, images, directory):
        for image in images.glob("*.jpg"):
            Image.new("L", (2, 2), 255).save(directory / (image.name + ".png"))
        (directory / "masks.json").write_text(json.dumps({
            "status": "complete", "settings": {}, "images": {},
        }))

    def report(self, status, **changes):
        settings = dict(backend="spirula", model="/model", confidence=.5,
                        dilate_fraction=0., max_masked_fraction=.8, labels=["sky"])
        settings.update(changes)
        (self.masks / "masks.json").write_text(json.dumps({
            "status": status, "settings": settings, "images": {},
        }))

    def test_empty_directory_after_license_failure_regenerates(self):
        prepare_masks.prepare()
        self.generate.assert_called_once()
        self.assertTrue((self.masks / "b.jpg.png").is_file())

    def test_partial_generation_resumes(self):
        self.report("partial")
        Image.new("L", (2, 2), 255).save(self.masks / "a.jpg.png")
        prepare_masks.prepare()
        self.generate.assert_called_once()

    def test_separate_mask_policies_resume_independently(self):
        train = dict(self.policy, labels=["person"])
        with patch.object(prepare_masks, "policies", return_value={
            "SFM_MASKS": self.policy, "TRAIN_MASKS": train,
        }):
            self.masks.rmdir()
            (self.output / "feature_masks").mkdir()
            (self.output / "train_masks").mkdir()
            prepare_masks.prepare()
        self.assertEqual(self.generate.call_count, 2)
        self.assertTrue((self.output / "feature_masks/b.jpg.png").is_file())
        self.assertTrue((self.output / "train_masks/b.jpg.png").is_file())

    def test_generated_masks_are_validated_before_sfm(self):
        def incomplete(settings, images, directory):
            Image.new("L", (2, 2), 255).save(directory / "a.jpg.png")
            self.report("complete")
        self.generate.side_effect = incomplete
        with self.assertRaisesRegex(ValueError, "b.jpg.png"):
            prepare_masks.prepare()

    def test_complete_masks_do_not_run_sam_even_with_partial_report(self):
        self.finish(self.policy, self.images, self.masks)
        self.report("partial")
        prepare_masks.prepare()
        self.generate.assert_not_called()

    def test_refuses_corruption_even_after_first_missing_mask(self):
        self.report("partial")
        (self.masks / "b.jpg.png").write_bytes(b"corrupt")
        with self.assertRaises(OSError):
            prepare_masks.prepare()
        self.generate.assert_not_called()

    def test_refuses_missing_masks_without_provenance_or_with_complete_report(self):
        for status in (None, "complete"):
            with self.subTest(status=status):
                if status:
                    self.report(status)
                else:
                    (self.masks / "orphan.txt").write_text("unknown")
                with self.assertRaisesRegex(ValueError, "Masque attendu absent"):
                    prepare_masks.prepare()
                self.generate.assert_not_called()

    def test_refuses_changed_policy_and_downstream_artifacts(self):
        self.report("partial", labels=["person"])
        with self.assertRaisesRegex(ValueError, "Labels"):
            prepare_masks.prepare()
        self.report("partial")
        (self.output / "sfm").mkdir()
        with self.assertRaisesRegex(ValueError, "déjà susceptibles"):
            prepare_masks.prepare()
        self.generate.assert_not_called()

    def test_external_masks_remain_strict(self):
        self.policy.clear()
        self.policy["external_dir"] = str(self.masks)
        with self.assertRaisesRegex(ValueError, "Masque attendu absent"):
            prepare_masks.prepare()
        self.generate.assert_not_called()

    def test_external_masks_are_copied_and_signed_without_generation(self):
        external = self.output / "external"
        external.mkdir()
        for image in self.images.glob("*.jpg"):
            Image.new("L", (2, 2), 255).save(external / (image.name + ".png"))
        self.masks.rmdir()
        self.policy.clear()
        self.policy["external_dir"] = str(external)
        prepare_masks.prepare()
        self.generate.assert_not_called()
        self.assertFalse(self.masks.is_symlink())
        self.assertTrue((self.masks / "a.jpg.png").is_file())
        report = json.loads((self.masks / "masks.json").read_text())
        self.assertEqual(report["settings"]["external_dir"], str(external))

    def test_changed_images_refuse_existing_masks(self):
        prepare_masks.prepare()
        self.generate.assert_called_once()
        prepare_masks.prepare()
        self.generate.assert_called_once()
        (self.images / "a.jpg").write_bytes(b"new-photo")
        with self.assertRaises(ValueError):
            prepare_masks.prepare()
        self.generate.assert_called_once()

    def test_existing_masks_report_verification_progress(self):
        self.finish(None, self.images, self.masks)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            prepare_masks.validate_masks(self.images, self.masks)
        self.assertIn("Vérification des masques", output.getvalue())
        self.assertIn("2/2 (100.0%)", output.getvalue())
        self.assertIn("Vérification des masques terminée : 2 masques vérifiés", output.getvalue())

    def test_shared_policies_link_feature_masks_to_training_masks(self):
        prepare_masks.prepare()
        feature = self.output / "feature_masks"
        self.assertTrue(feature.is_symlink())
        self.assertEqual(feature.resolve(), self.masks.resolve())

    def test_generation_failure_is_propagated(self):
        self.generate.side_effect = RuntimeError("license")
        with self.assertRaisesRegex(RuntimeError, "license"):
            prepare_masks.prepare()
        self.assertFalse((self.masks / "masks.json").exists())

    def test_sfm_marker_refuses_existing_sfm_with_other_policy(self):
        prepare_masks.prepare()
        (self.output / "sfm" / "sparse").mkdir(parents=True)
        other = dict(self.policy, labels=["person"])
        with patch.object(prepare_masks, "policies", return_value={
            "SFM_MASKS": other, "TRAIN_MASKS": other,
        }):
            with self.assertRaisesRegex(ValueError, "autre politique"):
                prepare_masks.prepare()

    def test_check_accepts_prepared_masks_and_rejects_missing_marker(self):
        prepare_masks.prepare()
        settings = prepare_masks.policies()
        prepare_masks.check(self.output, settings, perspective=False)
        (self.output / "sfm" / "sfm_mask_policy.json").unlink()
        with self.assertRaisesRegex(ValueError, "non préparée"):
            prepare_masks.check(self.output, settings, perspective=False)


class ImageMaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.images = self.root / "images"
        self.images.mkdir()
        Image.new("RGB", (4, 2), "white").save(self.images / "photo.png")
        self.fixed = self.root / "fixed.png"
        mask = Image.new("L", (4, 2), 255)
        mask.putpixel((3, 0), 0)
        mask.convert("1").save(self.fixed)
        self.env = patch.dict(os.environ, {
            "OUTPUT_DIR": str(self.root), "MASKS_IMAGE": str(self.fixed),
            "SFM_MASKS": "off", "TRAIN_MASKS": "off", "NUM_CPUS": "1",
        }, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_mask_alone_is_used_for_sfm_and_training_and_signed(self):
        with patch.object(prepare_masks, "generate") as generate:
            prepare_masks.prepare()
        generate.assert_not_called()
        for directory in ("feature_masks", "train_masks"):
            self.assertTrue((self.root / directory / "photo.png.png").is_symlink())
            with Image.open(self.root / directory / "photo.png.png") as mask:
                self.assertEqual(mask.getpixel((3, 0)), 0)
                self.assertEqual(mask.getpixel((0, 0)), 255)
        prepare_masks.check(self.root, prepare_masks.policies(), perspective=False)
        Image.new("L", (4, 2), 255).save(self.fixed)
        with self.assertRaisesRegex(ValueError, "autre politique"):
            prepare_masks.prepare()
        with self.assertRaisesRegex(ValueError, "non préparée"):
            prepare_masks.check(self.root, prepare_masks.policies(), perspective=False)

    def test_moved_image_mask_is_accepted_by_hash(self):
        prepare_masks.prepare()
        (self.root / "sfm/sparse").mkdir(parents=True)
        marker = self.root / "sfm/sfm_mask_policy.json"
        recorded = json.loads(marker.read_text())
        legacy = prepare_masks.sfm_signature(self.root, recorded["settings"], False, legacy=True)
        marker.write_text(json.dumps(dict(recorded, signature=legacy)))
        moved = self.root / "elsewhere.png"
        moved.write_bytes(self.fixed.read_bytes())
        os.environ["MASKS_IMAGE"] = str(moved)
        prepare_masks.prepare()
        prepare_masks.check(self.root, prepare_masks.policies(), perspective=False)
        Image.new("L", (4, 2), 255).save(moved)
        with self.assertRaisesRegex(ValueError, "autre politique"):
            prepare_masks.prepare()

    def test_mask_combines_with_external_without_modifying_source(self):
        external = self.root / "external"
        external.mkdir()
        mask = Image.new("L", (4, 2), 255)
        mask.putpixel((0, 1), 0)
        mask.save(external / "photo.png.png")
        os.environ.update(SFM_MASKS="on", TRAIN_MASKS="on",
                          SFM_MASKS_DIR=str(external), TRAIN_MASKS_DIR=str(external))
        prepare_masks.prepare()
        with Image.open(self.root / "train_masks/photo.png.png") as combined:
            self.assertEqual(combined.getpixel((0, 1)), 0)
            self.assertEqual(combined.getpixel((3, 0)), 0)
        with Image.open(external / "photo.png.png") as original:
            self.assertEqual(original.getpixel((3, 0)), 255)
        prepare_masks.check(self.root, prepare_masks.policies(), perspective=False)

    def test_invalid_mask_and_incompatible_images_fail(self):
        Image.new("RGB", (2, 2)).save(self.images / "other.png")
        with self.assertRaisesRegex(ValueError, "other.png"):
            prepare_masks.prepare()
        self.assertFalse((self.root / "train_masks").exists())
        Image.new("RGBA", (4, 2), (255, 255, 255, 128)).save(self.fixed)
        with self.assertRaisesRegex(ValueError, "transparence"):
            prepare_masks.prepare()


class TernaryTrainMasksTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.images = self.root / "images"
        self.images.mkdir()
        Image.new("RGB", (4, 2), "white").save(self.images / "photo.png")
        self.fixed = self.root / "fixed.png"
        fixed = Image.new("L", (4, 2), 255)
        fixed.putpixel((3, 0), 0)
        fixed.save(self.fixed)
        self.sam = self.root / "sam"
        self.sam.mkdir()
        sam = Image.new("L", (4, 2), 255)
        sam.putpixel((0, 1), 0)
        sam.save(self.sam / "photo.png.png")
        self.ignore_sam = self.root / "ignore_sam"
        self.ignore_sam.mkdir()
        ignore_sam = Image.new("L", (4, 2), 255)
        ignore_sam.putpixel((1, 1), 0)
        ignore_sam.save(self.ignore_sam / "photo.png.png")
        self.env = patch.dict(os.environ, {
            "OUTPUT_DIR": str(self.root), "MASKS_IMAGE": str(self.fixed), "TRAIN_BACKEND": "spirula",
            "SFM_MASKS": "off", "TRAIN_MASKS": "off", "TRAIN_MASKS_EMPTY_LABELS": "sky",
            "TRAIN_MASKS_IGNORE_LABELS": "", "NUM_CPUS": "1", "TRAIN_MASKS_DILATE": "0.002",
            "MASKS_ACCEPT_LICENSE": "false",
        }, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def codes(self, directory):
        import numpy as np
        with Image.open(directory / "photo.png.png") as mask:
            return np.asarray(mask).tolist()

    def write(self, empty, ignore, image_mask, edge=None):
        mask_array, settings = (None, None)
        if image_mask:
            mask_array, settings = prepare_masks.load_image_mask(self.fixed)
        prepare_masks.write_ternary_train_masks(self.images, empty, ignore, mask_array, settings,
                                                {"ignore": [], "empty": ["sky"]}, edge)
        return self.codes(self.root / "train_masks_ternary")

    def test_image_mask_and_sam_empty_and_ignore(self):
        self.assertEqual(self.write(self.sam, self.ignore_sam, True),
                         [[255, 255, 255, 0], [128, 0, 255, 255]])

    def test_image_mask_overrides_sam_empty(self):
        mask_array, settings = prepare_masks.load_image_mask(self.fixed)
        prepare_masks.write_ternary_train_masks(self.images, self.sam, None, mask_array, settings,
                                                {"ignore": [], "empty": ["sky"]}, None)
        self.assertEqual(self.codes(self.root / "train_masks_ternary"), [[255, 255, 255, 0], [128, 255, 255, 255]])

    def test_ternary_masks_are_reused_when_image_mask_moves(self):
        self.write(self.sam, self.ignore_sam, True)
        moved = self.root / "elsewhere.png"
        moved.write_bytes(self.fixed.read_bytes())
        os.environ["MASKS_IMAGE"] = str(moved)
        selected = {"backend": "spirula"}
        with patch.object(prepare_masks, "write_ternary_train_masks") as write:
            prepare_masks.prepare_ternary_train(self.images, self.root, selected)
        write.assert_not_called()

    def test_edge_pixels_with_value_are_ignored(self):
        import numpy as np
        Image.fromarray(np.array([[0, 128, 0, 128], [128, 0, 128, 128]], np.uint8)).save(self.images / "photo.png")
        # The image is 4x2, so every pixel is on the border: value 0 is ignored, the rest kept.
        self.assertEqual(self.write(None, None, False, edge=0),
                         [[0, 255, 0, 255], [255, 0, 255, 255]])

    def test_external_ternary_dir_is_base_and_image_mask_overrides(self):
        import numpy as np
        ext = self.root / "ext"
        ext.mkdir()
        Image.fromarray(np.array([[128, 255, 0, 255], [255, 128, 255, 255]], np.uint8)).save(ext / "photo.png.png")
        mask_array, settings = prepare_masks.load_image_mask(self.fixed)
        prepare_masks.write_ternary_train_masks(self.images, None, None, mask_array, settings,
                                                {"ignore": [], "empty": []}, None, ext)
        self.assertEqual(self.codes(self.root / "train_masks_ternary"), [[128, 255, 0, 0], [255, 128, 255, 255]])

    def test_external_dir_rejects_legacy_0_1_2_values(self):
        import numpy as np
        ext = self.root / "ext"
        ext.mkdir()
        Image.fromarray(np.array([[0, 1, 2, 1], [1, 0, 1, 1]], np.uint8)).save(ext / "photo.png.png")
        with self.assertRaisesRegex(ValueError, "hors 0, 128, 255"):
            prepare_masks.write_ternary_train_masks(self.images, None, None, None, None,
                                                    {"ignore": [], "empty": []}, None, ext)

    def test_training_without_sam_writes_image_mask_codes_only(self):
        prepare_masks.prepare()
        self.assertEqual(self.codes(self.root / "train_masks_ternary"), [[255, 255, 255, 0], [255, 255, 255, 255]])
        self.assertFalse((self.root / "train_masks").exists())
        prepare_masks.check(self.root, prepare_masks.policies(), perspective=False)


class SpirulaFeatureMaskTests(unittest.TestCase):
    def test_single_pass_three_class_output_keeps_spirula_convention(self):
        import numpy as np
        import generate_masks
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "photo.png"
            Image.new("RGB", (4, 2), "white").save(source)
            raw = root / "raw.png"
            # 0 = ignore (Spirula), 128 = feature/empty, 255 = keep.
            Image.fromarray(np.array([[0, 128, 255, 255], [255, 255, 128, 0]], np.uint8)).save(raw)
            codes, stats = generate_masks.spirula_keep(source, raw, 0.0, 1.0, True)
            self.assertEqual(codes.tolist(), [[0, 128, 255, 255], [255, 255, 128, 0]])
            self.assertEqual(stats["status"], "masked")


class ResourceSettingsTests(unittest.TestCase):
    def test_jobs_and_device_do_not_change_sfm_signature(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            (output / "images").mkdir()
            Image.new("RGB", (4, 2), "white").save(output / "images" / "photo.png")
            sfm = {"backend": "spirula", "model": "sam.ggml", "labels": ["sky"], "confidence": 0.5,
                   "dilate": 0.002, "max_masked_fraction": 0.8, "jobs": 1, "device": "cpu"}
            again = dict(sfm, jobs=8, device="cuda:0")
            self.assertEqual(prepare_masks.sfm_signature(output, sfm, False),
                             prepare_masks.sfm_signature(output, again, False))
            changed = dict(sfm, labels=["sky", "car"])
            self.assertNotEqual(prepare_masks.sfm_signature(output, sfm, False),
                                prepare_masks.sfm_signature(output, changed, False))


class EdgeMaskTests(unittest.TestCase):
    def test_binary_train_masks_exclude_border_pixels_with_edge_value(self):
        import numpy as np
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "images").mkdir()
            gray = np.full((3, 4), 200, np.uint8)
            gray[0, 0] = 0
            gray[1, 1] = 0
            Image.fromarray(gray).save(root / "images" / "photo.png")
            env = {"OUTPUT_DIR": str(root), "TRAIN_BACKEND": "nerfstudio", "SFM_MASKS": "off",
                   "TRAIN_MASKS": "off", "TRAIN_MASKS_EDGE_VALUE": "0", "NUM_CPUS": "1"}
            with patch.dict(os.environ, env, clear=True):
                prepare_masks.prepare()
            with Image.open(root / "train_masks" / "photo.png.png") as mask:
                codes = np.asarray(mask)
            self.assertEqual(codes[0, 0], 0)
            self.assertEqual(codes[1, 1], 255)
            self.assertEqual(codes[2, 3], 255)


if __name__ == "__main__":
    unittest.main()
