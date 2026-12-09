import struct
import tempfile
import unittest
from pathlib import Path

from tools.sfm.colmap.mvs_densify import check_mvs_camera_models


def write_cameras(path, model_id):
    path.write_bytes(struct.pack("<QIiQQ3d", 1, 1, model_id, 2, 2, 2.0, 1.0, 1.0))


class MvsCameraModelTest(unittest.TestCase):
    def test_equirectangular_is_refused_before_colmap(self):
        with tempfile.TemporaryDirectory() as temporary:
            cameras = Path(temporary) / "cameras.bin"
            write_cameras(cameras, 17)
            with self.assertRaisesRegex(SystemExit, "EQUIRECTANGULAR"):
                check_mvs_camera_models(cameras)

    def test_perspective_model_is_accepted(self):
        with tempfile.TemporaryDirectory() as temporary:
            cameras = Path(temporary) / "cameras.bin"
            write_cameras(cameras, 1)
            check_mvs_camera_models(cameras)
