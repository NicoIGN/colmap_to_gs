import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[3] / "install/spirula/install_spirula.sh"
GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def write_executable(path, text):
    path.write_text(text)
    path.chmod(0o755)


@unittest.skipUnless(shutil.which("git"), "Git requis")
class InstallTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.build_log = self.root / "build.log"
        self.origin = self.root / "origin"
        self.source = self.root / "spirula"
        self.script = SCRIPT
        self.model = self.root / "models" / "sam3-q4_0.ggml"
        (self.root / "conda").mkdir()

        # Le test se fait passer pour macOS afin d'éviter les contrôles Linux/Vulkan.
        write_executable(self.bin / "uname", "#!/bin/sh\necho Darwin\n")
        write_executable(self.bin / "sysctl", "#!/bin/sh\necho 2\n")
        write_executable(self.bin / "curl", (
            "#!/bin/sh\n"
            'if [ "${CURL_FAIL:-0}" = 1 ]; then exit 22; fi\n'
            'while [ "$1" != -o ]; do shift; done\n'
            'echo model > "$2"\n'
        ))

        self.origin.mkdir()
        write_executable(self.origin / "build_develop.bash", (
            "#!/bin/bash\n"
            "build_dir=build\n"
            "JOBS=2\n"
            "cmake() {\n"
            '  echo "$*" >> "$BUILD_LOG"\n'
            "  mkdir -p build\n"
            "  printf '#!/bin/sh\\nif [ \"$2\" = \"--help-all\" ] && "
            "[ \"${MISSING_MASK_HELP:-0}\" != 1 ]; then echo --mask-encoding; "
            "else echo test-version; fi\\n' > build/spirula\n"
            "  chmod +x build/spirula\n"
            "}\n"
            'echo ""\n'
            "# Propagate the build's exit status.\n"
            'if ! cmake --build "$build_dir" -j"${JOBS}"; then\n'
            '    echo "BUILD FAILED" >&2\n'
            "    exit 1\n"
            "fi\n"
        ))
        self.git("init", "-q", "-b", "fixture", cwd=self.origin)
        self.git("add", ".", cwd=self.origin)
        self.git("commit", "-qm", "initial", cwd=self.origin)
        self.git("clone", "-q", str(self.origin), str(self.source), cwd=self.root)

        self.env = dict(
            os.environ,
            **GIT_IDENTITY,
            PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            BUILD_LOG=str(self.build_log),
            CONDA_PREFIX=str(self.root / "conda"),
            SPIRULA_REPO_DIR=str(self.source),
            SPIRULA_SAM3_MODEL=str(self.model),
            SPIRULA_GIT_TAG="fixture",
        )

    def git(self, *args, cwd):
        subprocess.run(
            ["git", *args], cwd=cwd, check=True, capture_output=True,
            env=dict(os.environ, **GIT_IDENTITY),
        )

    def run_installer(self, *args, **env):
        return subprocess.run(
            ["bash", str(self.script), *args], cwd=self.root,
            env=dict(self.env, **env), capture_output=True, text=True, timeout=60,
        )

    def install_test_mask_patch(self):
        (self.origin / "config.txt").write_text("original\n")
        self.git("add", "config.txt", cwd=self.origin)
        self.git("commit", "-qm", "add config", cwd=self.origin)
        directory = self.root / "project" / "install" / "spirula"
        directory.mkdir(parents=True)
        self.script = directory / "install_spirula.sh"
        shutil.copyfile(SCRIPT, self.script)
        shutil.copytree(SCRIPT.parent / "patch" / "build-target", directory / "patch" / "build-target")
        patch_dir = directory / "patch" / "fixture"
        patch_dir.mkdir()
        (patch_dir / "0004-ternary-train-masks.patch").write_text(
            "diff --git a/config.txt b/config.txt\n"
            "--- a/config.txt\n"
            "+++ b/config.txt\n"
            "@@ -1 +1 @@\n"
            "-original\n"
            "+patched\n"
            "diff --git a/src/data/tests/ternary_region_mask_test.cpp b/src/data/tests/ternary_region_mask_test.cpp\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/src/data/tests/ternary_region_mask_test.cpp\n"
            "@@ -0,0 +1 @@\n"
            "+new test\n"
        )

    def builds(self):
        if not self.build_log.exists():
            return 0
        return len(self.build_log.read_text().splitlines())

    def commit_upstream(self):
        (self.origin / "change.txt").write_text("new")
        self.git("add", "change.txt", cwd=self.origin)
        self.git("commit", "-qm", "change", cwd=self.origin)

    def test_default_skips_when_executable_exists(self):
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.builds(), 1)
        self.assertIn("--target spirula", self.build_log.read_text())
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Rien à faire", result.stdout)
        self.assertEqual(self.builds(), 1)

    def test_update_recompiles_even_when_repo_unchanged(self):
        self.assertEqual(self.run_installer().returncode, 0)
        result = self.run_installer("--update")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Recompilation avec conservation des artefacts", result.stdout)
        self.assertEqual(self.builds(), 2)

    def test_update_rebuilds_on_change_and_keeps_artifacts(self):
        self.assertEqual(self.run_installer().returncode, 0)
        marker = self.source / "build" / "marker.o"
        marker.write_text("artifact")
        self.commit_upstream()
        result = self.run_installer("--update")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.source / "change.txt").read_text(), "new")
        self.assertIn("Recompilation avec conservation des artefacts", result.stdout)
        self.assertEqual(self.builds(), 2)
        self.assertEqual(marker.read_text(), "artifact")

    def test_clean_removes_build_directory(self):
        self.assertEqual(self.run_installer().returncode, 0)
        marker = self.source / "build" / "marker.o"
        marker.write_text("artifact")
        result = self.run_installer("--clean")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker.exists())
        self.assertEqual(self.builds(), 2)

    def test_failed_model_download_leaves_no_model(self):
        result = self.run_installer(CURL_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.model.exists())

    def test_incompatible_build_script_fails_instead_of_building_all(self):
        write_executable(self.origin / "build_develop.bash", "#!/bin/bash\nexit 0\n")
        self.git("add", "build_develop.bash", cwd=self.origin)
        self.git("commit", "-qm", "change build script", cwd=self.origin)
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("impossible de limiter la compilation", result.stdout)
        self.assertEqual(self.builds(), 0)

    def test_master_style_build_targets_spirula(self):
        script = self.origin / "build_develop.bash"
        script.write_text(script.read_text().replace(
            'if ! cmake --build "$build_dir" -j"${JOBS}"; then',
            'ss_build=(cmake --build "$build_dir" -j"${JOBS}")\n'
            '[ "$ss_warnings" = at-end ] && ss_build=(python3 tools/check_build_warnings.py -- "${ss_build[@]}")\n'
            'if ! "${ss_build[@]}"; then',
        ))
        self.git("add", "build_develop.bash", cwd=self.origin)
        self.git("commit", "-qm", "change build script", cwd=self.origin)
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("--target spirula", self.build_log.read_text())

    def test_mask_patch_keeps_existing_untracked_roi_test(self):
        self.install_test_mask_patch()
        old_test = self.source / "src/data/tests/ternary_region_mask_test.cpp"
        old_test.parent.mkdir(parents=True)
        old_test.write_text("user test, older version\n")
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Test ROI non suivi déjà présent", result.stdout)
        self.assertEqual(old_test.read_text(), "user test, older version\n")
        self.assertEqual((self.source / "config.txt").read_text(), "patched\n")
        self.assertEqual(self.builds(), 1)

    def test_mask_patch_adds_test_on_fresh_install_and_updates(self):
        self.install_test_mask_patch()
        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stdout)
        test = self.source / "src/data/tests/ternary_region_mask_test.cpp"
        self.assertEqual(test.read_text(), "new test\n")
        result = self.run_installer("--update")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(test.read_text(), "new test\n")
        self.assertEqual((self.source / "config.txt").read_text(), "patched\n")

    def test_inapplicable_mask_patch_stops_install(self):
        self.install_test_mask_patch()
        (self.origin / "config.txt").write_text("different\n")
        self.git("add", "config.txt", cwd=self.origin)
        self.git("commit", "-qm", "incompatible config", cwd=self.origin)
        result = self.run_installer()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Correctif de masques ternaires non applicable", result.stdout)
        self.assertEqual(self.builds(), 0)

    def test_mask_patch_requires_built_binary_to_expose_option(self):
        self.install_test_mask_patch()
        result = self.run_installer(MISSING_MASK_HELP="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Le binaire compilé ne contient pas --mask-encoding", result.stdout)


if __name__ == "__main__":
    unittest.main()
