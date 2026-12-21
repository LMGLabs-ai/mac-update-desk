"""Exercise the actual tag transport and verifier without GitHub or a real signing key."""
import json
import os
from pathlib import Path
import plistlib
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import self_update as updater


class ReleaseFeedTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.env = dict(HOME=directory.name, PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1")
        self.feed = self.root / "feed"
        self.feed.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Release Test")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "gpg.format", "ssh")
        self.key = self.root / "fixture"
        subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", self.key],
                       check=True, env=self.env, timeout=10)
        self.git("config", "user.signingKey", str(self.key))
        self.signers = self.root / "signers"
        self.signers.write_text('update-desk namespaces="git" ' + self.key.with_suffix(".pub").read_text())
        for attr, value in (("REPO", self.feed.as_uri()), ("SIGNERS", self.signers)):
            change = patch.object(updater, attr, value)
            change.start()
            self.addCleanup(change.stop)
        (self.feed / "desk.py").write_text("# reviewed source")
        self.git("add", "desk.py")
        self.git("commit", "-qm", "fixture")

    def git(self, *args):
        return subprocess.check_output(["/usr/bin/git", *args], cwd=self.feed, env=self.env,
                                       text=True, stderr=subprocess.DEVNULL, timeout=10).strip()

    def check(self, current="0.2.4", beta=True, approved=None):
        with tempfile.TemporaryDirectory(dir=self.root) as folder:
            return updater.release(Path(folder), self.env, current, beta, approved)

    def test_signed_newer_release_only(self):
        self.git("tag", "-s", "v0.2.5-beta", "-m", "Review each update.")
        release = self.check()
        self.assertEqual(release["version"], "0.2.5")
        self.assertEqual(release["notes"], "Review each update.")
        self.assertEqual(release["commit"], self.git("rev-parse", "HEAD"))
        self.assertEqual(release, self.check(approved=release["tagID"]))
        self.assertIsNone(self.check(current="0.2.5"))
        self.assertIsNone(self.check(current="0.2.6"))
        with self.assertRaisesRegex(updater.UpdateError, "channel"):
            self.check(beta=False)
        self.git("tag", "-s", "v0.2.10", "-m", "Stable release")
        self.assertEqual(self.check(beta=False)["version"], "0.2.10")

    def test_rejects_tag_replacement_and_wrong_signer(self):
        self.git("tag", "-s", "v0.2.5-beta", "-m", "Original")
        tag = self.check()["tagID"]
        self.git("tag", "-sf", "v0.2.5-beta", "-m", "Changed")
        with self.assertRaisesRegex(updater.UpdateError, "changed"):
            self.check(approved=tag)
        self.signers.write_text("")
        with self.assertRaisesRegex(updater.UpdateError, "signature"):
            self.check()

    def test_rejects_unsigned_and_relabelled_tags(self):
        self.git("tag", "-a", "v0.2.5", "-m", "Unsigned")
        with self.assertRaises(updater.UpdateError):
            self.check()
        self.git("tag", "-s", "v0.2.6", "-m", "Signed")
        self.git("update-ref", "refs/tags/v9.9.9", self.git("rev-parse", "v0.2.6"))
        with self.assertRaises(updater.UpdateError):
            self.check()

    def test_swap_keeps_previous_copy_and_rejects_downgrades(self):
        apps = self.root / "Applications"
        apps.mkdir(mode=0o700)
        current = apps / "Update Desk.app"
        current.mkdir()
        (current / "before").touch()
        staged = apps / "stage"
        staged.mkdir()
        (staged / "after").touch()
        installed = dict(CFBundleIdentifier="local.updatedesk.mac", CFBundleVersion="6",
                         CFBundleShortVersionString="0.2.4")
        info = dict(installed, CFBundleShortVersionString="0.2.5", UpdateDeskBeta=True)
        choice = dict(version="0.2.5", beta=True)
        with patch("self_update.bundle_info", side_effect=lambda path: info if path == staged else installed):
            with self.assertRaises(updater.UpdateError):
                updater.swap(current, installed, staged, choice)
            self.assertTrue((current / "before").is_file())
            info["CFBundleVersion"] = "7"
            backup = updater.swap(current, installed, staged, choice)
        self.assertTrue((current / "after").is_file())
        self.assertTrue((backup / "before").is_file())

    def installed_app(self):
        target = self.root / "Applications/Update Desk.app"
        (target / "Contents/Resources").mkdir(mode=0o700, parents=True)
        info = dict(CFBundleIdentifier="local.updatedesk.mac", CFBundleVersion="6",
                    CFBundleShortVersionString="0.2.4", UpdateDeskBeta=True)
        (target / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
        return target

    def test_release_check_uses_account_temp_directory(self):
        temp = self.root / "account tmp"
        temp.mkdir(mode=0o700)
        with patch.object(updater, "release", return_value=None) as release:
            updater.update(self.installed_app(), dict(self.env, TMPDIR=str(temp)))
        self.assertEqual(release.call_args.args[0].parent, temp)
        self.assertFalse(list(temp.iterdir()))

    def signed_builder(self, script):
        for name in updater.INPUTS:
            (self.feed / name).write_text("# fixture")
        (self.feed / "release-signers").write_bytes(self.signers.read_bytes())
        (self.feed / "build-app.sh").write_text(script)
        self.git("add", ".")
        self.git("commit", "-qm", "build fixture")
        self.git("tag", "-s", "v0.2.5-beta", "-m", "Build fixture")

    def test_check_is_read_only_and_failed_build_leaves_app_in_place(self):
        target = self.installed_app()
        plist = target / "Contents/Info.plist"
        info = plistlib.loads(plist.read_bytes())
        self.signed_builder('touch "$HOME/attempted"\nexit 42\n')
        check = updater.update(target, self.env)
        marker = self.root / "attempted"
        self.assertFalse(marker.exists())
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            updater.update(target, self.env, check["release"]["tagID"])
        self.assertEqual(failure.exception.returncode, 42)
        self.assertTrue(marker.exists())
        self.assertEqual(plistlib.loads(plist.read_bytes()), info)
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_cancel_release_check_stops_git_child(self):
        # Simulate a stalled transport with a local git subprocess. Signal only
        # the isolated Python helper, just as the Cancel button does.
        script = """
import os, runpy, signal, sys
helper = runpy.run_path(sys.argv[1])
alias = 'alias.stall=!echo $$ > child && kill -TERM "$HELPER" && exec /bin/sleep 12'
signal.signal(signal.SIGTERM, helper["interrupt"])
try:
    helper["git"](os.getcwd(), dict(os.environ, HELPER=str(os.getpid())), "-c", alias, "stall")
except KeyboardInterrupt:
    sys.exit(1)
"""
        marker = self.feed / "child"
        try:
            proc = subprocess.run(
                ["/usr/bin/python3", "-I", "-B", "-c", script, updater.ROOT / "self_update.py"],
                cwd=self.feed, env=self.env, start_new_session=True, capture_output=True, timeout=9)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertEqual(proc.stderr, b"")
            with self.assertRaises(ProcessLookupError):
                os.kill(int(marker.read_text()), 0)
            marker.unlink()
        finally:
            if marker.exists():
                try:
                    os.kill(int(marker.read_text()), signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_interrupt_stops_builder_and_removes_staging(self):
        target = self.installed_app()
        resources = target / "Contents/Resources"
        shutil.copy(updater.ROOT / "install.py", resources)
        shutil.copy(self.signers, resources / "release-signers")
        (resources / "desk.py").write_text("import os\ndef preflight(): return None, dict(os.environ)\n")
        source = (updater.ROOT / "self_update.py").read_text()
        (resources / "self_update.py").write_text(source.replace(
            "https://github.com/LMGLabs-ai/mac-update-desk.git", self.feed.as_uri()))
        self.signed_builder('print $$ > "$HOME/child.tmp"\nmv "$HOME/child.tmp" "$HOME/child"\nexec /bin/sleep 25\n')
        tag = self.git("rev-parse", "refs/tags/v0.2.5-beta")
        script = """
import os, pwd, runpy, sys
from types import SimpleNamespace
pwd.getpwuid = lambda uid: SimpleNamespace(pw_dir=os.getcwd())
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
        marker = self.root / "child"
        temp = self.root / "account tmp"
        temp.mkdir(mode=0o700)
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(sig=sig), subprocess.Popen(
                    ["/usr/bin/python3", "-I", "-B", "-c", script, resources / "self_update.py", tag],
                    cwd=self.root, env=dict(self.env, TMPDIR=str(temp), GIT_ALLOW_PROTOCOL="file"),
                    start_new_session=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
                try:
                    deadline = time.monotonic() + 10
                    while not marker.exists() and proc.poll() is None and time.monotonic() < deadline:
                        time.sleep(0.02)
                    proc.send_signal(sig)
                    output, errors = proc.communicate(timeout=8)
                    self.assertTrue(marker.exists(), (output, errors))
                    self.assertEqual(proc.returncode, 1)
                    self.assertIn("interrupted", json.loads(output)["error"])
                    self.assertEqual(errors, "")
                    self.assertEqual(list(target.parent.iterdir()), [target])
                    self.assertFalse(list(temp.iterdir()))
                    with self.assertRaises(ProcessLookupError):
                        os.kill(int(marker.read_text()), 0)
                    marker.unlink()
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    if marker.exists():
                        try:
                            os.kill(int(marker.read_text()), signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        marker.unlink()
