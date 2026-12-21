"""Exercise the installer in a disposable home, without opening an app."""
import contextlib
import io
import os
import shutil
import signal
import time
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import install


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="desk test ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        shutil.copyfile(Path(__file__).with_name("install.py"), self.home / "install.py")
        self.helper = self.home / "desk.py"
        shutil.copyfile(Path(__file__).with_name("desk.py"), self.helper)
        # Use the real account preflight with a synthetic Homebrew executable check.
        with self.helper.open("a") as helper:
            helper.write("\ndef check_binary(binary, uid): pass\n")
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
        builder.chmod(0o644)
        self.apps.mkdir()
        with self.assertRaises(subprocess.CalledProcessError) as error:
            install.build_and_install(self.home, self.target, {"PATH": "/usr/bin:/bin"})
        self.assertEqual(error.exception.returncode, 42)
        self.assertFalse((self.home / "build").exists())
        self.assertEqual(list(self.apps.iterdir()), [])

    def test_interrupted_build_cleans_up(self):
        # Stub prerequisite checks and the build, keeping the real signal handlers.
        script = """
import runpy, subprocess
from unittest.mock import patch
run = subprocess.run
def stub_tools(args, **kwargs):
    if args[0] == '/usr/bin/xcrun':
        return subprocess.CompletedProcess(args, 0)
    return run(args, **kwargs)
with patch('os.access', return_value=True), patch('subprocess.run', stub_tools):
    runpy.run_path('install.py', run_name='__main__')
"""
        builder = self.home / "build-app.sh"
        builder.write_text('#!/bin/zsh -f\nmkdir "$1/unfinished"\ntouch ready\nexec /bin/sleep 12\n')
        builder.chmod(0o700)
        marker = self.home / "ready"
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(sig=sig), subprocess.Popen(
                    ["/usr/bin/python3", "-I", "-B", "-c", script],
                    cwd=self.home, env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
                    start_new_session=True, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, text=True) as proc:
                deadline = time.monotonic() + 5
                while not marker.exists() and proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                proc.send_signal(sig)
                _, stderr = proc.communicate(timeout=6)
                self.assertTrue(marker.exists(), stderr)
                marker.unlink()
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn("Installation interrupted", stderr)
                self.assertNotIn("Traceback", stderr)
                self.assertEqual(list(self.apps.iterdir()), [])

    def test_rejects_untrusted_homebrew_before_build(self):
        with self.helper.open("a") as helper:
            helper.write("""
def check_binary(binary, uid):
    from types import SimpleNamespace
    check_mode(SimpleNamespace(st_mode=0o100755, st_uid=uid+1), uid, 80, False)
""")
        with patch.object(install, "__file__", str(self.home / "install.py")), \
                patch.dict(os.environ, HOME=str(self.home)), patch("os.access", return_value=True), \
                patch("install.build_and_install") as build, \
                self.assertRaisesRegex(SystemExit, "ownership and permissions"):
            install.main()
        build.assert_not_called()
        self.assertFalse(self.apps.exists())

    def test_compiler_prerequisite_rejects_before_creating_apps(self):
        with patch.object(install, "__file__", str(self.home / "install.py")), \
                patch.dict(os.environ, HOME=str(self.home)), patch("os.access", return_value=True), \
                patch("subprocess.check_output", return_value="/tmp/"), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1)), \
                self.assertRaisesRegex(SystemExit, "Swift compiler"):
            install.main()
        self.assertFalse(self.apps.exists())

    def test_build_tools_receive_only_account_environment(self):
        bad = dict(HOME=str(self.home), SDKROOT="invalid", DEVELOPER_DIR="invalid",
                   SWIFT_EXEC="invalid", TOOLCHAINS="invalid", DYLD_LIBRARY_PATH="invalid")
        with patch.object(install, "__file__", str(self.home / "install.py")), \
                patch.dict(os.environ, bad), patch("os.access", return_value=True), \
                patch("subprocess.check_output", return_value="/tmp/"), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as check, \
                patch("install.build_and_install") as build:
            install.main()
        env = build.call_args.args[2]
        self.assertEqual(set(env), {"HOME", "USER", "LOGNAME", "TMPDIR", "PATH", "LC_ALL"})
        self.assertEqual(env["PATH"], "/usr/bin:/bin:/usr/sbin:/sbin")
        self.assertEqual(check.call_args.kwargs["env"], env)
