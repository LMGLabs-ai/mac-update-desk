"""Test the release checker against disposable, offline Git histories."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = {"HOME": temp.name, "PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1"}
        for role in ("AUTHOR", "COMMITTER"):
            self.env[f"GIT_{role}_NAME"] = "Release Fixture"
            self.env[f"GIT_{role}_EMAIL"] = "test@example.invalid"
        self.git("init", "-q")
        shutil.copyfile(Path(__file__).with_name("verify-release.py"), self.root / "verify-release.py")
        (self.root / "build-app.sh").write_text("""cat <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleVersion</key><string>3</string>
<key>UpdateDeskBeta</key><true/>
<key>CFBundleShortVersionString</key><string>0.2.1</string>
</dict></plist>
PLIST
""")
        self.readme = self.root / "README.md"
        self.readme.write_text("**Beta 0.2.1 (build 3)**\n")
        self.pin = self.snapshot()
        self.url = "https://github.com/LMGLabs-ai/mac-update-desk"
        self.command = f"""[source]({self.url}/tree/{self.pin})
```sh
(d=$(/usr/bin/mktemp -d) && trap '/bin/rm -rf -- "$d"' EXIT && trap 'exit 130' INT && trap 'exit 143' TERM && trap 'exit 129' HUP && unset SDKROOT DEVELOPER_DIR TOOLCHAINS SWIFT_EXEC && /usr/bin/git clone -qn {self.url}.git "$d" && /usr/bin/git -C "$d" checkout -q --detach {self.pin} && /usr/bin/python3 -I "$d/install.py")
```
"""

    def git(self, *args):
        return subprocess.check_output(["/usr/bin/git", *args], cwd=self.root, env=self.env,
                                       text=True, timeout=5).strip()

    def snapshot(self, *parents):
        self.git("add", ".")
        return self.git("commit-tree", self.git("write-tree"), *parents, "-m", "fixture")

    def verify(self, command=None, version="0.2.1", build="3", related=True, label="Beta "):
        self.readme.write_text(f"**{label}{version} (build {build})**\n" + (command or self.command))
        head = self.snapshot("-p", self.pin) if related else self.snapshot()
        self.git("update-ref", "HEAD", head)
        return subprocess.run([sys.executable, "-I", "-B", "verify-release.py"], cwd=self.root,
                              env=self.env, capture_output=True, text=True, timeout=10)

    def test_matching_release(self):
        result = self.verify()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(self.pin, result.stdout)

    def change_source(self, text):
        self.readme.write_text(text)
        previous = self.pin
        self.pin = self.snapshot()
        self.command = self.command.replace(previous, self.pin)

    def test_rejects_stale_install_references_in_source(self):
        for extra in (f"[old]({self.url}/tree/{self.pin})", f"git clone {self.url}.git",
                      f"checkout -q --detach {self.pin}"):
            with self.subTest(extra=extra):
                self.change_source("**Beta 0.2.1 (build 3)**\n" + extra)
                result = self.verify()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("local install steps", result.stderr)

    def test_rejects_beta_label_drift(self):
        result = self.verify(label="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Beta", result.stderr)
        self.change_source("**0.2.1 (build 3)**\n")
        self.assertNotEqual(self.verify().returncode, 0)

    def test_release_without_beta_label(self):
        script = self.root / "build-app.sh"
        script.write_text(script.read_text().replace("<true/>", "<false/>"))
        self.change_source("**0.2.1 (build 3)**\n")
        result = self.verify(label="")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_incorrect_bundle_channel(self):
        self.change_source("**0.2.1 (build 3)**\n")
        result = self.verify(label="")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("channel", result.stderr)

    def test_rejects_altered_install_steps(self):
        for token in ("mktemp -d", "trap ", "unset SDKROOT", "-I ", "/install.py"):
            with self.subTest(token=token):
                result = self.verify(self.command.replace(token, "changed"))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("clone", result.stderr)

    def test_rejects_other_clone_url(self):
        result = self.verify(self.command.replace(self.url + ".git", "https://example.invalid/repo.git"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("clone", result.stderr)

    def test_rejects_version_or_build_drift(self):
        for change in (dict(version="0.2.2"), dict(build="4")):
            with self.subTest(change=change):
                result = self.verify(**change)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("version", result.stderr)

    def test_rejects_unrelated_pin_with_matching_files(self):
        result = self.verify(related=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ancestor", result.stderr)

    def test_rejects_stale_code(self):
        (self.root / "desk.py").write_text("# changed\n")
        result = self.verify()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Stale installer", result.stderr)
