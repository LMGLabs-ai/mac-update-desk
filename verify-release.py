"""Verify the local release commit and its installer pin without using the network."""
from pathlib import Path
import plistlib
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
REPO = "https://github.com/LMGLabs-ai/mac-update-desk"


def git(*args):
    return subprocess.check_output(["/usr/bin/git", *args], cwd=ROOT, text=True).strip()


def verify_version(readme):
    script = git("show", "HEAD:build-app.sh")
    template = re.search(r"<<'PLIST'\n(.*?)\nPLIST\n?", script, re.S)
    if not template:
        sys.exit("Missing app version metadata.")
    info = plistlib.loads(template[1].encode())
    versions = re.findall(r"^\*\*Beta ([0-9.]+) \(build ([0-9]+)\)\*\*", readme, re.M)
    if versions != [(info.get("CFBundleShortVersionString"), info.get("CFBundleVersion"))]:
        sys.exit("README version and build must match the app bundle.")


def main():
    readme = git("show", "HEAD:README.md")
    pins = re.findall(r"checkout -q --detach ([0-9a-f]{40}) ", readme)
    links = re.findall(re.escape(REPO) + r"/tree/([0-9a-f]{40})\)", readme)
    if len(pins) != 1 or links != pins:
        sys.exit("Expected one installer command and a matching source link.")
    pin = pins[0]
    clone = f'/usr/bin/git clone -qn {REPO}.git "$d" && /usr/bin/git -C "$d" checkout -q --detach {pin} '
    if clone not in readme or readme.count("git clone ") != 1:
        sys.exit("The installer must clone the repository linked in the README.")
    if subprocess.run(["/usr/bin/git", "merge-base", "--is-ancestor", pin, "HEAD"], cwd=ROOT).returncode:
        sys.exit("The pinned source must be an ancestor of HEAD. Check the full Git history.")
    if git("diff", "--name-only", pin, "HEAD", "--", ".", ":(exclude)README.md"):
        sys.exit("Stale installer. Pin a snapshot matching all files except README.md.")
    source = git("show", pin + ":README.md")
    if "checkout -q --detach" in source:
        sys.exit("The source snapshot must only contain the local install steps.")
    verify_version(readme)
    verify_version(source)
    if git("status", "--porcelain"):
        sys.exit("Commit or set aside local changes before verifying a release.")
    print("Verified installer source", pin)


if __name__ == "__main__":
    main()
