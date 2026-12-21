"""Build a local, per-user copy of Update Desk. Never launch it or run brew."""
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile


def require_empty_slot(target):
    if os.path.lexists(target):
        sys.exit(f"{target} already exists. Move it aside before installing again.")


def main():
    if sys.platform != "darwin" or os.getuid() == 0 or os.getuid() != os.geteuid():
        sys.exit("Run as your normal macOS account without sudo.")
    apps = Path.home() / "Applications"
    target = apps / "Update Desk.app"
    if not os.path.lexists(apps):
        apps.mkdir(mode=0o700)
    info = apps.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        sys.exit("Use an Applications folder owned by you, without symlinks or shared write access.")
    require_empty_slot(target)
    if sys.version_info < (3, 9) or int(os.uname().release.split(".")[0]) < 22:
        sys.exit("Update Desk requires macOS 13 or newer and Apple’s Python 3.9 or newer.")
    brew = "/opt/homebrew/bin/brew" if os.uname().machine == "arm64" else "/usr/local/bin/brew"
    if not os.access(brew, os.X_OK):
        sys.exit(f"Homebrew is required at {brew}. See https://brew.sh/ and use a native Terminal.")
    if subprocess.run(["/usr/bin/xcrun", "--find", "swiftc"], stdout=subprocess.DEVNULL).returncode:
        sys.exit("Apple’s Swift compiler is required. Check your Command Line Tools.")
    source = Path(__file__).resolve().parent
    print("Building Update Desk…", flush=True)
    env = dict(os.environ, PATH="/usr/bin:/bin:/usr/sbin:/sbin")
    build_and_install(source, target, env)
    print(f"Installed {target}\nOpen Update Desk from Finder to check for updates.")


def build_and_install(source, target, env):
    # Keep the entire build on the destination volume for an atomic move.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".update-desk-") as tmp:
        bundle = subprocess.check_output([str(source / "build-app.sh"), tmp], cwd=source,
                                         env=env, text=True).rstrip("\n")
        staged = Path(bundle)
        if staged.name != target.name or staged.parent.parent != Path(tmp) or staged.is_symlink():
            sys.exit("Unexpected build output. Installation stopped.")
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", staged], check=True)
        require_empty_slot(target)
        staged.rename(target)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Installation failed. {error}")
