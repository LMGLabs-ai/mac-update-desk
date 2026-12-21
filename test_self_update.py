"""Exercise the actual tag transport and verifier without GitHub or a real signing key."""
import os
from pathlib import Path
import subprocess
import tempfile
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

    def test_check_is_read_only_and_failed_build_leaves_app_in_place(self):
        import plistlib

        target = self.root / "Applications/Update Desk.app"
        (target / "Contents").mkdir(mode=0o700, parents=True)
        info = dict(CFBundleIdentifier="local.updatedesk.mac", CFBundleVersion="6",
                    CFBundleShortVersionString="0.2.4", UpdateDeskBeta=True)
        plist = target / "Contents/Info.plist"
        plist.write_bytes(plistlib.dumps(info))
        for name in updater.INPUTS:
            (self.feed / name).write_text("# fixture")
        (self.feed / "release-signers").write_bytes(self.signers.read_bytes())
        (self.feed / "build-app.sh").write_text('touch "$HOME/attempted"\nexit 42\n')
        self.git("add", ".")
        self.git("commit", "-qm", "build fixture")
        self.git("tag", "-s", "v0.2.5-beta", "-m", "Should fail to build")
        check = updater.update(target, self.env)
        marker = self.root / "attempted"
        self.assertFalse(marker.exists())
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            updater.update(target, self.env, check["release"]["tagID"])
        self.assertEqual(failure.exception.returncode, 42)
        self.assertTrue(marker.exists())
        self.assertEqual(plistlib.loads(plist.read_bytes()), info)
        self.assertEqual(list(target.parent.iterdir()), [target])
