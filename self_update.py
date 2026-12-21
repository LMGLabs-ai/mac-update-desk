"""On-demand updates from signed Update Desk tags. Never execute a checkout."""
import ctypes
import fcntl
import json
import os
from pathlib import Path
import plistlib
import pwd
import re
import runpy
import signal
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
SIGNERS = ROOT / "release-signers"
REPO = "https://github.com/LMGLabs-ai/mac-update-desk.git"
TAG = re.compile(r"v((?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2})(-beta)?")
INPUTS = ("build-app.sh", "AppIcon.swift", "UpdateDesk.swift", "desk.py", "install.py",
          "self_update.py", "release-signers", "LICENSE")


class UpdateError(Exception):
    pass


INTERRUPTS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def ignore_interrupts():
    for sig in INTERRUPTS:
        signal.signal(sig, signal.SIG_IGN)


def interrupt(signum, frame):
    # Allow the installer to stop its build group and unwind both temporary folders.
    ignore_interrupts()
    raise KeyboardInterrupt


def git(folder, env, *args):
    command = ["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "-c", "fetch.fsckObjects=true",
               "-c", "http.followRedirects=false", "-c", "protocol.ext.allow=never", *args]
    try:
        with subprocess.Popen(command, cwd=folder, start_new_session=True, stdin=subprocess.DEVNULL,
                              env=dict(env, GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1"),
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            try:
                output, _ = proc.communicate(timeout=60)
            except (KeyboardInterrupt, subprocess.TimeoutExpired, OSError):
                # Git may have launched an HTTPS transport in the same session.
                runpy.run_path(str(ROOT / "desk.py"))["stop_group"](proc)
                raise
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, command)
            return output
    except subprocess.SubprocessError:
        raise UpdateError("Couldn’t read releases. Check your connection and GitHub access in Terminal.") from None


def version_key(version):
    return tuple(map(int, version.split(".")))


def release(folder, env, current, beta, approved=None):
    git(folder, env, "init", "-q", "--bare", "--template=")
    refs = git(folder, env, "ls-remote", "--tags", "--refs", REPO, "refs/tags/v*")
    candidates = []
    for line in refs.decode().splitlines():
        oid, ref = line.split("\t")
        tag = ref.removeprefix("refs/tags/")
        match = TAG.fullmatch(tag)
        if not match or (match[2] and not beta) or not re.fullmatch("[0-9a-f]{40}", oid):
            continue
        candidates.append((version_key(match[1]), not match[2], tag, oid))
    if not candidates:
        raise UpdateError("No releases are available for this channel.")
    version, stable, tag, oid = max(candidates)
    if approved is not None and (approved != oid or version <= version_key(current)):
        raise UpdateError("The release changed. Check for updates again.")
    if version < version_key(current):
        return None

    ref = "refs/tags/" + tag
    git(folder, env, "fetch", "-q", "--depth=1", "--no-tags", REPO, ref + ":" + ref)
    if git(folder, env, "rev-parse", ref).decode().strip() != oid:
        raise UpdateError("The release changed. Check for updates again.")
    raw = git(folder, env, "cat-file", "tag", oid)
    payload, marker, signature = raw.partition(b"-----BEGIN SSH SIGNATURE-----")
    if not marker or len(raw) > 16384:
        raise UpdateError("Missing or invalid release signature.")
    sig = folder / "signature"
    sig.write_bytes(marker + signature)
    verified = subprocess.run(["/usr/bin/ssh-keygen", "-Y", "verify", "-n", "git", "-I", "update-desk",
                               "-f", SIGNERS, "-s", sig], input=payload, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, env=env, timeout=10)
    if verified.returncode:
        raise UpdateError("Release signature verification failed. No changes made.")
    header, _, notes = payload.decode().partition("\n\n")
    match = re.fullmatch(r"object ([0-9a-f]{40})\ntype commit\ntag " + re.escape(tag) + r"\ntagger [^\n]+", header)
    if not match or not notes.strip():
        raise UpdateError("The signed release does not match its tag.")
    if version == version_key(current):
        return None
    return dict(version=TAG.fullmatch(tag)[1], beta=not stable, tagID=oid, commit=match[1], notes=notes.strip())


def bundle_info(app):
    with (app / "Contents/Info.plist").open("rb") as handle:
        info = plistlib.load(handle)
    if (app.is_symlink() or info.get("CFBundleIdentifier") != "local.updatedesk.mac"
            or not TAG.fullmatch("v" + info["CFBundleShortVersionString"])):
        raise UpdateError("This copy of Update Desk can’t be replaced.")
    return info


def swap(target, installed, staged, choice):
    info = bundle_info(staged)
    if (info["CFBundleShortVersionString"] != choice["version"]
            or info.get("UpdateDeskBeta") != choice["beta"]
            or int(info["CFBundleVersion"]) <= int(installed["CFBundleVersion"])
            or version_key(choice["version"]) <= version_key(installed["CFBundleShortVersionString"])
            or bundle_info(target) != installed):
        raise UpdateError("The build or installed version changed. No update was applied.")
    # Both names are on the same volume. RENAME_SWAP leaves the old app at backup.
    folder = Path(tempfile.mkdtemp(prefix="Update Desk Backup ", dir=target.parent))
    backup = folder / "Update Desk.app.backup"
    staged.rename(backup)
    swap_names = ctypes.CDLL(None, use_errno=True).renamex_np
    swap_names.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    if swap_names(os.fsencode(target), os.fsencode(backup), 0x00000002):
        backup.rename(staged)
        folder.rmdir()
        raise UpdateError("macOS couldn’t replace Update Desk. The existing app is unchanged.")
    return backup


def install_release(folder, env, target, installed, choice):
    installer = runpy.run_path(str(ROOT / "install.py"))
    installer["check_folder"](target.parent)
    installer["check_folder"](target)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".update-desk-") as tmp:
        source = Path(tmp) / "source"
        source.mkdir()
        # Materialize only signed build inputs, without checkout filters or symlinks.
        for name in INPUTS:
            (source / name).write_bytes(git(folder, env, "cat-file", "blob", choice["commit"] + ":" + name))
        if (source / "release-signers").read_bytes() != SIGNERS.read_bytes():
            raise UpdateError("The release signing key changed. Review the source before reinstalling.")
        staged = installer["verified_build"](source, tmp, target, env)
        if __name__ == "__main__":
            # Finish the atomic swap and send its result before this helper exits.
            ignore_interrupts()
        return swap(target, installed, staged, choice)


def update(target, env, approved=None):
    # Serialize checks and replacements across multiple instances of the app.
    lock = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UpdateError("Another update is in progress. Try again later.") from None
        installed = bundle_info(target)
        current = installed["CFBundleShortVersionString"]
        with tempfile.TemporaryDirectory(dir=env.get("TMPDIR")) as tmp:
            folder = Path(tmp)
            choice = release(folder, env, current, installed.get("UpdateDeskBeta", True), approved)
            if approved is not None:
                if not choice:
                    raise UpdateError("No newer version is available.")
                install_release(folder, env, target, installed, choice)
                return dict(installed=True)
            return dict(current=current, release=choice)
    finally:
        os.close(lock)


def main():
    if sys.platform != "darwin" or not os.getuid() or os.getuid() != os.geteuid():
        raise UpdateError("Use a regular macOS account.")
    target = Path(pwd.getpwuid(os.getuid()).pw_dir) / "Applications/Update Desk.app"
    if ROOT != target / "Contents/Resources":
        raise UpdateError("Open the installed copy in ~/Applications to check for updates.")
    args = sys.argv[1:]
    if args and (len(args) != 1 or not re.fullmatch("[0-9a-f]{40}", args[0])):
        raise UpdateError("Invalid release selection.")
    desk = runpy.run_path(str(ROOT / "desk.py"))
    try:
        _, env = desk["preflight"]()
    except desk["Stop"] as error:
        raise UpdateError(str(error)) from None
    return update(target, env, args[0] if args else None)


if __name__ == "__main__":
    try:
        for sig in INTERRUPTS:
            signal.signal(sig, interrupt)
        print(json.dumps(main()))
    except KeyboardInterrupt:
        print(json.dumps(dict(error="Update interrupted. Check the installed version before retrying.")))
        sys.exit(1)
    except (UpdateError, SystemExit) as error:
        print(json.dumps(dict(error=str(error))))
        sys.exit(1)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, plistlib.InvalidFileException):
        print(json.dumps(dict(error="Update failed. Check your developer tools, disk space and ~/Applications.")))
        sys.exit(1)
