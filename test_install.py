"""Exercise the installer in a disposable home, without opening an app."""
import contextlib
import io
import os
import shutil
from types import SimpleNamespace
import signal
import time
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import install


# Substitute the account record as well as HOME in child processes.
TEST_ACCOUNT = """
import os, pwd, runpy
from types import SimpleNamespace
pwd.getpwuid = lambda uid: SimpleNamespace(pw_dir=os.getcwd(), pw_name='tester')
"""


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="desk test ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        account = patch("pwd.getpwuid", return_value=SimpleNamespace(pw_dir=temp.name, pw_name="tester"))
        account.start()
        self.addCleanup(account.stop)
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

    def install(self, home=None):
        return subprocess.run(
            ["/usr/bin/python3", "-I", "-B", "-c",
             TEST_ACCOUNT + "runpy.run_path('install.py', run_name='__main__')"],
            cwd=self.home, env={"HOME": str(home or self.home), "PATH": "/usr/bin:/bin"},
            capture_output=True, text=True, timeout=10)

    def test_rejects_mismatched_home(self):
        result = self.install(self.home / "other")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HOME", result.stderr)
        self.assertFalse(self.apps.exists())
        self.assertFalse((self.home / "other").exists())

    def test_install_failure_omits_local_paths(self):
        (self.home / "build-app.sh").write_text('echo "$PWD" >&2\nexit 42\n')
        result = self.install()
        self.assertIn("exit 42", result.stderr)
        self.assertNotIn(str(self.home), result.stderr)
        self.assertFalse(self.target.exists())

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

    def stage(self, script, verify=None):
        self.apps.mkdir(exist_ok=True)
        (self.home / "build-app.sh").write_text(
            'set -eu\napp="$1/local.fixture/Update Desk.app"\n' + script + '\nprint -r -- "$app"\n')
        with patch("install.subprocess.run", side_effect=verify) as sign:
            install.build_and_install(self.home, self.target, {"PATH": "/usr/bin:/bin"})
        return sign

    def test_installs_verified_bundle_and_cleans_stage(self):
        sign = self.stage('mkdir -p "$app"\ntouch "$app/verified"')
        command = sign.call_args.args[0]
        self.assertEqual(command[:-1], ["/usr/bin/codesign", "--verify", "--strict"])
        self.assertTrue(sign.call_args.kwargs["check"])
        self.assertEqual(command[-1].parent.parent.parent, self.apps)
        self.assertEqual(list(self.apps.iterdir()), [self.target])
        self.assertTrue((self.target / "verified").is_file())

    def test_rejects_invalid_staging_output(self):
        for script in ('mkdir -p "$app"; echo noise', 'app="$PWD/Update Desk.app"; mkdir "$app"',
                       'mkdir "$1/local.fixture"; ln -s "$PWD" "$app"',
                       'ln -s "$PWD" "$1/local.fixture"', 'mkdir "$1/local.fixture"; touch "$app"'):
            with self.subTest(script=script), self.assertRaisesRegex(SystemExit, "Unexpected build"):
                self.stage(script)
            self.assertEqual(list(self.apps.iterdir()), [])

    def test_rejects_bundle_that_would_fail_self_update(self):
        with self.assertRaisesRegex(SystemExit, "Update Desk.app"):
            self.stage('mkdir -p "$app"; chmod 775 "$app"')
        self.assertFalse(self.target.exists())

    def test_failed_signature_preserves_empty_slot(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.stage('mkdir -p "$app"', subprocess.CalledProcessError(1, "codesign"))
        self.assertEqual(list(self.apps.iterdir()), [])

    def test_app_appearing_during_build_is_preserved(self):
        def create_existing(*args, **kwargs):
            self.target.mkdir()
            (self.target / "keep").touch()
        with self.assertRaisesRegex(SystemExit, "already exists"):
            self.stage('mkdir -p "$app"', create_existing)
        self.assertTrue((self.target / "keep").exists())
        self.assertEqual(list(self.apps.iterdir()), [self.target])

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

    def test_timeout_cleanup_survives_interrupt_and_restores_handlers(self):
        before = {sig: signal.getsignal(sig) for sig in install.INTERRUPTS}

        def check_grace_period(_):
            for sig in install.INTERRUPTS:
                self.assertEqual(signal.getsignal(sig), signal.SIG_IGN)
            signal.raise_signal(signal.SIGINT)

        with patch("install.subprocess.Popen") as spawn, patch("install.os.killpg") as kill, \
                patch("install.time.sleep", side_effect=check_grace_period):
            proc = spawn.return_value.__enter__.return_value
            proc.communicate.side_effect = subprocess.TimeoutExpired("fixture", 600)
            with self.assertRaises(subprocess.TimeoutExpired):
                install.build(self.home, str(self.home), {})
            self.assertEqual([c.args[1] for c in kill.call_args_list], [signal.SIGTERM, signal.SIGKILL])
        self.assertEqual({sig: signal.getsignal(sig) for sig in install.INTERRUPTS}, before)

    def test_interrupted_build_cleans_up(self):
        # Stub prerequisite checks and the build, keeping the real signal handlers.
        script = TEST_ACCOUNT + """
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
                patch("subprocess.check_output", side_effect=lambda cmd, **kw: "0" if "sysctl" in cmd[0] else "/tmp/"), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 1)), \
                self.assertRaisesRegex(SystemExit, "Swift compiler"):
            install.main()
        self.assertFalse(self.apps.exists())

    def test_build_tools_receive_only_account_environment(self):
        bad = dict(HOME=str(self.home), SDKROOT="invalid", DEVELOPER_DIR="invalid",
                   SWIFT_EXEC="invalid", TOOLCHAINS="invalid", DYLD_LIBRARY_PATH="invalid")
        with patch.object(install, "__file__", str(self.home / "install.py")), \
                patch.dict(os.environ, bad), patch("os.access", return_value=True), \
                patch("subprocess.check_output", side_effect=lambda cmd, **kw: "0" if "sysctl" in cmd[0] else "/tmp/"), \
                patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as check, \
                patch("install.build_and_install") as build:
            install.main()
        env = build.call_args.args[2]
        self.assertEqual(set(env), {"HOME", "USER", "LOGNAME", "TMPDIR", "PATH", "LC_ALL"})
        self.assertEqual(env["PATH"], "/usr/bin:/bin:/usr/sbin:/sbin")
        self.assertEqual(check.call_args.kwargs["env"], env)
