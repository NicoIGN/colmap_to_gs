import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from tools.sfm import resume


def write_tar(path, members, state):
    with tarfile.open(path, "w") as archive:
        data = json.dumps(state).encode()
        info = tarfile.TarInfo("state.json")
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))
        for name in members:
            info = tarfile.TarInfo(name)
            info.size = 0
            archive.addfile(info, io.BytesIO(b""))


class NativeCheckpointTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.splats = Path(self.tmp.name)
        self.weights = ["world.means.npy", "world.opacities.npy"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_latest_complete_native_checkpoint_is_selected(self):
        write_tar(self.splats / "chkpt_step-000004000.tar", self.weights, {"full_resume": True})
        write_tar(self.splats / "chkpt_step-000006000.tar", self.weights, {"full_resume": True})
        self.assertEqual(resume.resumable_native_checkpoint(self.splats),
                         str(self.splats / "chkpt_step-000006000.tar"))

    def test_incomplete_or_partial_checkpoints_are_skipped(self):
        write_tar(self.splats / "chkpt_step-000004000.tar", self.weights, {"full_resume": True})
        write_tar(self.splats / "chkpt_step-000006000.tar", ["world.quats.npy"], {"full_resume": True})
        write_tar(self.splats / "chkpt_step-000008000.tar", self.weights, {"full_resume": False})
        (self.splats / "chkpt_step-000010000.tar.tmp").write_bytes(b"partial")
        self.assertEqual(resume.resumable_native_checkpoint(self.splats),
                         str(self.splats / "chkpt_step-000004000.tar"))

    def test_no_resumable_checkpoint_returns_empty(self):
        write_tar(self.splats / "chkpt_step-000006000.tar", [], {"full_resume": True})
        self.assertEqual(resume.resumable_native_checkpoint(self.splats), "")


if __name__ == "__main__":
    unittest.main()
