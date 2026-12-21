"""Verify the local release commit and its installer pin without using the network."""
from pathlib import Path
import re
import subprocess
import sys


def git(*args):
    return subprocess.check_output(["/usr/bin/git", *args], cwd=Path(__file__).resolve().parent,
                                   text=True).strip()


def main():
    readme = git("show", "HEAD:README.md")
    pins = re.findall(r"checkout -q --detach ([0-9a-f]{40}) ", readme)
    links = re.findall(r"https://github\.com/LMGLabs-ai/mac-update-desk/tree/([0-9a-f]{40})\)", readme)
    if len(pins) != 1 or links != pins:
        sys.exit("Expected one installer command and a matching source link.")
    pin = pins[0]
    if git("diff", "--name-only", pin, "HEAD", "--", ".", ":(exclude)README.md"):
        sys.exit("Stale installer. Pin a snapshot matching all files except README.md.")
    source = git("show", pin + ":README.md")
    if "checkout -q --detach" in source:
        sys.exit("The source snapshot must only contain the local install steps.")
    if git("status", "--porcelain"):
        sys.exit("Commit or set aside local changes before verifying a release.")
    print("Verified installer source", pin)


if __name__ == "__main__":
    main()
