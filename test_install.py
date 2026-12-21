"""Exercise the installer in a disposable home, without opening an app."""
import shutil
from pathlib import Path
import subprocess
import tempfile
import unittest

import install


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="desk test ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        shutil.copyfile(Path(__file__).with_name("install.py"), self.home / "install.py")
        self.apps = self.home / "Applications"
        self.target = self.apps / "Update Desk.app"

    def install(self):
        return subprocess.run(
            ["/usr/bin/python3", "-I", "-B", "install.py"],
            cwd=self.home, env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
            capture_output=True, text=True, timeout=10)

    def test_existing_app_is_preserved(self):
        self.target.mkdir(parents=True)
        marker = self.target / "keep"
        marker.write_text("existing")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(marker.read_text(), "existing")

    def test_refuses_symlinked_applications_folder(self):
        self.apps.symlink_to(self.home / "missing")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Applications folder", result.stderr)

    def test_refuses_shared_directory(self):
        self.apps.mkdir()
        self.apps.chmod(0o777)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Applications folder", result.stderr)
        self.assertFalse(self.target.exists())

    def test_dangling_link_is_preserved(self):
        self.apps.mkdir()
        self.target.symlink_to(self.home / "missing")
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already exists", result.stderr)
        self.assertTrue(self.target.is_symlink())

    def test_build_failure_leaves_no_staging_or_source_artifacts(self):
        builder = self.home / "build-app.sh"
        builder.write_text('#!/bin/sh\nmkdir -p "${1:-build}/unfinished"\nexit 42\n')
        builder.chmod(0o700)
        self.apps.mkdir()
        with self.assertRaises(subprocess.CalledProcessError) as error:
            install.build_and_install(self.home, self.target, {"PATH": "/usr/bin:/bin"})
        self.assertEqual(error.exception.returncode, 42)
        self.assertFalse((self.home / "build").exists())
        self.assertEqual(list(self.apps.iterdir()), [])
