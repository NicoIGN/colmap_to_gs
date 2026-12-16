import subprocess
from pathlib import Path
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]


class ExportInitSparseTest(unittest.TestCase):
    def run_helper(self, blocks_count, final_name, tag="", gauge_text=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        blocks = root / "blocks"
        for index in range(blocks_count):
            block = blocks / f"block_{index:03d}"
            block.mkdir(parents=True)
            for name in ("cameras", "images", "points3D"):
                (block / f"{name}.bin").write_bytes(f"{name}-{index}".encode())
        final = root / final_name
        gauge = root / "gauge.txt"
        if gauge_text is not None:
            gauge.write_text(gauge_text)
        script = (
            f'source "{REPO}/tools/export/export.sh"; SPLIT_NUM_BLOCKS={blocks_count}; '
            f'export_init_sparse "{blocks}" "{final}" "{tag}" "{gauge if gauge_text is not None else ""}"'
        )
        subprocess.run(["bash", "-c", script], check=True)
        return root / "colmap"

    def test_single_block_uses_splat_stem_as_prefix(self):
        colmap = self.run_helper(1, "Paris_tile_002_006.splat")
        for name in ("cameras", "images", "points3D"):
            self.assertEqual((colmap / "Paris_tile_002_006" / f"{name}.bin").read_text(), f"{name}-0")

    def test_model_tag_is_inserted_before_the_block_suffix(self):
        colmap = self.run_helper(1, "Paris.splat", "_model_3")
        self.assertEqual((colmap / "Paris_model_3" / "images.bin").read_text(), "images-0")

    def test_several_blocks_are_suffixed_by_block_id(self):
        colmap = self.run_helper(2, "Paris.splat")
        self.assertEqual((colmap / "Paris" / "block_001" / "points3D.bin").read_text(), "points3D-1")
        self.assertFalse((colmap / "Paris" / "cameras.bin").exists())


    def test_gauge_is_copied_into_each_model_and_block_folder(self):
        colmap = self.run_helper(2, "Paris.splat", "_model_1", gauge_text="origin_lat 48.85\n")
        for block in ("block_000", "block_001"):
            self.assertEqual((colmap / "Paris_model_1" / block / "gauge.txt").read_text(), "origin_lat 48.85\n")

    def test_gauge_is_copied_next_to_single_model_sparse(self):
        colmap = self.run_helper(1, "Paris.splat", "_model_2", gauge_text="origin_lat 48.85\n")
        self.assertEqual((colmap / "Paris_model_2" / "gauge.txt").read_text(), "origin_lat 48.85\n")


class ExportGaugeTest(unittest.TestCase):
    def test_gauge_is_copied_into_colmap_folder(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        gauge = root / "gauge.txt"
        gauge.write_text("origin_lat 48.85\norigin_lon 2.35\n")
        final = root / "Paris.splat"
        script = f'source "{REPO}/tools/export/export.sh"; export_gauge "{gauge}" "{final}"'
        subprocess.run(["bash", "-c", script], check=True)
        self.assertEqual((root / "colmap/Paris/gauge.txt").read_text(), gauge.read_text())


class ExportInputsMarkerTest(unittest.TestCase):
    def test_inputs_json_is_copied_beside_splat_with_stem_prefix(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "inputs.json").write_text('{"images": 3}')
        final = root / "splats/Paris_tile_002_006.splat"
        final.parent.mkdir()
        script = (f'source "{REPO}/tools/export/export.sh"; '
                  f'export_inputs_marker "{root / "inputs.json"}" "{final}"')
        subprocess.run(["bash", "-c", script], check=True)
        self.assertEqual((final.parent / "Paris_tile_002_006_inputs.json").read_text(), '{"images": 3}')


if __name__ == "__main__":
    unittest.main()
