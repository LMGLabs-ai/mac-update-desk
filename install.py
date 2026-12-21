"""Build a local, per-user copy of Update Desk. Never launch it or run brew."""
from contextlib import suppress
import os
from pathlib import Path
import pwd
import runpy
import signal
import stat
import subprocess
import sys
import tempfile
import time


def require_empty_slot(target):
    if os.path.lexists(target):
        sys.exit("~/Applications/Update Desk.app already exists. Move it aside before installing again.")


def check_folder(apps):
    info = apps.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        if apps.name == "Update Desk.app":
            sys.exit("Update Desk.app must belong to your account and disallow shared writes. "
                     "Check its permissions or reinstall from a reviewed copy.")
        sys.exit("Use an Applications folder owned by you, without symlinks or shared write access. "
                 "In Finder, select ~/Applications and check Get Info → Sharing & Permissions.")


def main():
    if sys.platform != "darwin" or os.getuid() == 0 or os.getuid() != os.geteuid():
        sys.exit("Run as your normal macOS account without sudo.")
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if not home.is_absolute() or home.resolve() != Path.home().resolve():
        sys.exit("HOME must match your account’s home folder. Retry from a normal Terminal session.")
    apps = home / "Applications"
    target = apps / "Update Desk.app"
    if os.path.lexists(apps):
        check_folder(apps)
        require_empty_slot(target)
    if sys.version_info < (3, 9) or int(os.uname().release.split(".")[0]) < 22:
        sys.exit("Update Desk requires macOS 13 or newer and Apple’s Python 3.9 or newer.")
    source = Path(__file__).resolve().parent
    # Isolated Python omits the checkout from sys.path. Load only this adjacent file.
    desk = runpy.run_path(str(source / "desk.py"))
    try:
        _, env = desk["preflight"]()
    except desk["Stop"] as error:
        sys.exit(str(error))
    if subprocess.run(["/usr/bin/xcrun", "--find", "swiftc"], env=env, timeout=30,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        sys.exit("Apple’s Swift compiler is required. Check your Command Line Tools.")
    apps.mkdir(mode=0o700, exist_ok=True)
    check_folder(apps)
    require_empty_slot(target)
    print("Building Update Desk…", flush=True)
    build_and_install(source, target, env)
    print("Installed ~/Applications/Update Desk.app\nOpen Update Desk from Finder to check for updates.")


def build(source, tmp, env):
    command = ["/bin/zsh", "-f", str(source / "build-app.sh"), tmp]
    with subprocess.Popen(command, cwd=source, env=env, start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as proc:
        try:
            output, _ = proc.communicate(timeout=600)
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            # Stop compilers before removing the directory they are writing to.
            previous = {sig: signal.signal(sig, signal.SIG_IGN) for sig in INTERRUPTS}
            try:
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGTERM)
                    time.sleep(0.5)
                proc.poll()
                with suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with suppress(subprocess.TimeoutExpired, PermissionError):
                    proc.wait(timeout=5)
            finally:
                for sig, handler in previous.items():
                    signal.signal(sig, handler)
            raise
        if proc.returncode:
            raise subprocess.CalledProcessError(proc.returncode, command)
        return Path(output.rstrip("\n"))


def verified_build(source, tmp, target, env):
    staged = build(source, tmp, env)
    if (staged.name != target.name or staged.parent.parent != Path(tmp)
            or staged.parent.is_symlink() or staged.is_symlink() or not staged.is_dir()):
        sys.exit("Unexpected build output. Installation stopped.")
    check_folder(staged)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", staged], check=True, env=env,
                   stderr=subprocess.DEVNULL, timeout=30)
    return staged


def build_and_install(source, target, env):
    # Keep the entire build on the destination volume for an atomic move.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".update-desk-") as tmp:
        staged = verified_build(source, tmp, target, env)
        require_empty_slot(target)
        staged.rename(target)


INTERRUPTS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def interrupt(signum, frame):
    # Let the first interruption unwind the build and staging directory.
    for sig in INTERRUPTS:
        signal.signal(sig, signal.SIG_IGN)
    raise KeyboardInterrupt


if __name__ == "__main__":
    for sig in INTERRUPTS:
        signal.signal(sig, interrupt)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Installation interrupted. Check ~/Applications before retrying.")
    except subprocess.TimeoutExpired:
        sys.exit("Installation timed out. Check Apple’s Command Line Tools.")
    except subprocess.CalledProcessError as error:
        sys.exit(f"Build or signature check failed (exit {error.returncode}). Check Apple’s Command Line Tools.")
    except (OSError, KeyError, RuntimeError, UnicodeError):
        sys.exit("Installation failed. Check your account, free space and access to ~/Applications.")
