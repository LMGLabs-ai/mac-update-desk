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
    versions = re.findall(r"^\*\*(Beta )?([0-9.]+) \(build ([0-9]+)\)\*\*", readme, re.M)
    if len(versions) != 1 or versions[0][1:] != (info.get("CFBundleShortVersionString"), info.get("CFBundleVersion")):
        sys.exit("README version and build must match the app bundle.")
    if info.get("UpdateDeskBeta") is not bool(versions[0][0]):
        sys.exit("Beta label must match the app update channel.")
    return versions[0][0]


def main():
    readme = git("show", "HEAD:README.md")
    pins = re.findall(r"checkout -q --detach ([0-9a-f]{40}) ", readme)
    links = re.findall(re.escape(REPO) + r"/tree/([0-9a-f]{40})\)", readme)
    if len(pins) != 1 or links != pins:
        sys.exit("Expected one installer command and a matching source link.")
    pin = pins[0]
    expected = (
        '(d=$(/usr/bin/mktemp -d) && '
        'trap \'/bin/rm -rf -- "$d"\' EXIT && '
        "trap 'exit 130' INT && "
        "trap 'exit 143' TERM && "
        "trap 'exit 129' HUP && "
        'unset SDKROOT DEVELOPER_DIR TOOLCHAINS SWIFT_EXEC && '
        f'/usr/bin/git clone -qn {REPO}.git "$d" && '
        f'/usr/bin/git -C "$d" checkout -q --detach {pin} && '
        '/usr/bin/python3 -I "$d/install.py")'
    )
    block = f"```sh\n{expected}\n```"
    if block not in readme or readme.count("git clone ") != 1:
        sys.exit("Expected the complete temporary checkout, clone, cleanup and isolated install command.")
    if subprocess.run(["/usr/bin/git", "merge-base", "--is-ancestor", pin, "HEAD"], cwd=ROOT).returncode:
        sys.exit("The pinned source must be an ancestor of HEAD. Check the full Git history.")
    if git("diff", "--name-only", pin, "HEAD", "--", ".", ":(exclude)README.md"):
        sys.exit("Stale installer. Pin a snapshot matching all files except README.md.")
    source = git("show", pin + ":README.md")
    if any(marker in source for marker in ("checkout -q --detach", "git clone ", f"{REPO}/tree/")):
        sys.exit("The source snapshot must only contain the local install steps.")
    if verify_version(readme) != verify_version(source):
        sys.exit("Beta labels must match in the source and release READMEs.")
    if git("status", "--porcelain"):
        sys.exit("Commit or set aside local changes before verifying a release.")
    print("Verified installer source", pin)


if __name__ == "__main__":
    main()
