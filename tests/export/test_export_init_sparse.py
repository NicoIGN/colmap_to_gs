import subprocess
from pathlib import Path
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[2]


class ExportInitSparseTest(unittest.TestCase):
    def run_helper(self, blocks_count, final_name, tag=""):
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
        script = (
            f'source "{REPO}/tools/export/export.sh"; SPLIT_NUM_BLOCKS={blocks_count}; '
            f'export_init_sparse "{blocks}" "{final}" "{tag}"'
        )
        subprocess.run(["bash", "-c", script], check=True)
        return root / "colmap"

    def test_single_block_uses_splat_stem_as_prefix(self):
        colmap = self.run_helper(1, "Paris_tile_002_006.splat")
        for name in ("cameras", "images", "points3D"):
            self.assertEqual((colmap / f"Paris_tile_002_006_{name}.bin").read_text(), f"{name}-0")

    def test_model_tag_is_inserted_before_the_block_suffix(self):
        colmap = self.run_helper(1, "Paris.splat", "_model_3")
        self.assertEqual((colmap / "Paris_model_3_images.bin").read_text(), "images-0")

    def test_several_blocks_are_suffixed_by_block_id(self):
        colmap = self.run_helper(2, "Paris.splat")
        self.assertEqual((colmap / "Paris_block_001_points3D.bin").read_text(), "points3D-1")
        self.assertFalse((colmap / "Paris_cameras.bin").exists())


if __name__ == "__main__":
    unittest.main()
