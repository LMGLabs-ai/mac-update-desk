"""Review and apply selected Homebrew updates on macOS."""
import argparse
import fcntl
import grp
import json
import os
import pwd
import re
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import NamedTuple


class Stop(Exception):
    pass


class Update(NamedTuple):
    key: str
    versions: tuple[str, ...]
    target: str
    held: bool
    reason: str

    @property
    def installed(self):
        return ", ".join(self.versions)

    def window_row(self):
        return dict(key=self.key, installed=self.installed, target=self.target, held=self.held, reason=self.reason)

    def label(self):
        return f"{self.key}  {self.installed} → {self.target}" + (f"  [review only] {self.reason}" if self.held else "")


TOKEN = r"[a-z0-9][a-z0-9+_.@-]*"
PIN_REASON = "Homebrew has pinned this version to prevent automatic changes."
REPORT_NAME = re.compile(rf"(?:{TOKEN}/{TOKEN}/)?{TOKEN}", re.ASCII | re.I)


def cask_token(name):
    # A pin may be tap-qualified even when the outdated report uses the short name.
    return name.rsplit("/", 1)[-1].lower()


def cask_pins(run):
    # Cask pinning shipped in 5.1.12 and --no-quit in 5.1.14. Never guess a pin.
    version = re.match(r"Homebrew (\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:[-\s]|$)", run(["--version"]))
    if not version or tuple(map(int, version.groups())) < (5, 1, 14):
        return None
    pins = run(["list", "--cask", "--pinned"]).splitlines()
    if any(not REPORT_NAME.fullmatch(name) for name in pins):
        raise Stop("Could not verify pinned apps. Check Homebrew before retrying.")
    return {cask_token(name) for name in pins}


def scan(run, *, greedy=True, only=None):
    args = ["outdated", "--json=v2"]
    if greedy and (not only or only.startswith("cask:")):
        args.append("--greedy")
    if only:
        kind, name = only.split(":", 1)
        if kind not in ("formula", "cask") or not re.fullmatch(TOKEN, name):
            raise Stop("Invalid selection.")
        args.extend(["--" + kind, "--", name])
    raw = run(args)
    try:
        data = json.loads(raw)
        updates = {}
        missing_pins = None
        if isinstance(data["casks"], list) and any("pinned" not in row for row in data["casks"]):
            missing_pins = cask_pins(run)
        for group, kind in (("formulae", "formula"), ("casks", "cask")):
            if not isinstance(data[group], list):
                raise ValueError
            for row in data[group]:
                name = row["name"]
                if not REPORT_NAME.fullmatch(name):
                    raise ValueError
                pinned = row["pinned"] if kind == "formula" or "pinned" in row else (
                    missing_pins is None or cask_token(name) in missing_pins)
                versions, target = row["installed_versions"], row["current_version"]
                if not isinstance(versions, list) or not versions or type(pinned) is not bool:
                    raise ValueError
                if any(not isinstance(v, str) or not v or re.search(r"[\x00-\x1f\x7f]", v)
                       for v in versions + [target]):
                    raise ValueError
                key = kind + ":" + name
                if key in updates:
                    raise ValueError
                if any(not v.isascii() or len(v) > 200 for v in versions + [target]):
                    updates[key] = Update(key, ("Unknown",), "Unknown", True,
                                          "Unusual version format. Check this item in Homebrew.")
                    continue
                unstable = any(v.upper().startswith("HEAD") or " " in v or v.lower() == "latest"
                               for v in versions + [target])
                reason = ""
                if "pinned" not in row and missing_pins is None:
                    reason = "App pin status unavailable. Run brew update and check again with Homebrew 5.1.14 or newer."
                elif unstable or target in versions:
                    reason = "The new version is ambiguous or already installed. Check it in Homebrew."
                elif pinned:
                    reason = PIN_REASON
                elif not re.fullmatch(TOKEN, name):
                    reason = "This package uses a custom source or name. Review it in Homebrew."
                updates[key] = Update(key, tuple(versions), target, bool(reason), reason)
        return updates
    except (KeyError, ValueError, TypeError, RecursionError):
        raise Stop("Unexpected Homebrew report. Check brew outdated manually.") from None


def apply(keys, updates, run):
    if not keys or len(set(keys)) != len(keys):
        raise Stop("Select one or more distinct updates.")
    for key in keys:
        if key not in updates or updates[key].held:
            raise Stop("Selection unavailable or held. Scan again.")
    completed = False
    for kind in ("formula", "cask"):
        batch = [key for key in keys if key.startswith(kind + ":")]
        if not batch:
            continue
        print(f"Checking {kind} selection…", flush=True)
        started = False
        try:
            fresh = scan(run)
            pending = batch if completed else keys
            if any(fresh.get(key) != updates[key] for key in pending):
                raise Stop("Selection changed. Scan again.")
            flags = ["--formula"] if kind == "formula" else [
                "--cask", "--greedy", "--require-sha", "--no-quit"]
            print(f"Updating {len(batch)} {kind} package(s). Keep this window open…", flush=True)
            started = True
            run(["upgrade", *flags, "--", *(key.split(":")[1] for key in batch)])
        except KeyboardInterrupt:
            if completed or started:
                raise
            raise Stop("Interrupted before any upgrades started.") from None
        except Stop as error:
            prior = " Earlier upgrades may have completed." if completed else ""
            warning = " Check for partial changes." if completed or started else " No upgrades started."
            raise Stop(f"{kind} phase stopped. {error}{prior}{warning}") from None
        completed = True
    print("Checking results…", flush=True)
    try:
        remaining = scan(run)
    except Stop as error:
        raise Stop(f"Updates ran but verification failed. {error}") from None
    outdated = [key for key in keys if key in remaining]
    if outdated:
        raise Stop("Updates still reported outdated — " + ", ".join(outdated))
    return f"{len(keys)} selected item(s) no longer outdated according to Homebrew."


def choose(items, ask):
    answer = ask("\nEnter numbers separated by spaces or commas, or Return to cancel: ").strip()
    if not answer:
        return []
    answer = re.split(r"\s*,\s*|\s+", answer)
    if len(set(answer)) != len(answer):
        raise Stop("Select each number only once.")
    if any(not re.fullmatch("[1-9][0-9]{0,5}", n) or int(n) > len(items) for n in answer):
        raise Stop("Invalid number. Nothing selected.")
    selected = [items[int(n) - 1] for n in answer]
    if any(item.held for item in selected):
        raise Stop("Selection includes a review only item.")
    return selected


def pick(updates, ask):
    items = list(updates.values())
    print("\nHomebrew updates · review only items cannot be selected\n")
    for index, item in enumerate(items, 1):
        print(f"{index:3}  {item.label()}")
    if all(item.held for item in items):
        return None
    for attempt in range(3):
        try:
            selected = choose(items, ask)
            break
        except Stop as error:
            if attempt == 2:
                raise
            print(error)
    if not selected:
        return []
    print("\n" + "\n".join(item.label() for item in selected))
    if any(item.key.startswith("cask:") for item in selected):
        print("Some apps update themselves. Check their versions before replacing them.")
    print("Homebrew may change dependencies and run installers. Save work and close selected apps.")
    if ask("Type UPDATE to proceed: ") != "UPDATE":
        return []
    return [item.key for item in selected]


def main(argv, run, ask=input):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", nargs="+", metavar="ID", help="upgrade these exact package IDs without prompting")
    mode.add_argument("--pick", action="store_true", help="select updates by number")
    mode.add_argument("--auto", nargs="+", metavar="formula:NAME",
                      help="upgrade eligible allowlisted formulae only")
    args = parser.parse_args(argv)
    requested = args.auto or args.apply or []
    pattern = ("formula:" if args.auto else "(?:formula|cask):") + TOKEN
    if len(set(requested)) != len(requested) or any(not re.fullmatch(pattern, k) for k in requested):
        raise Stop("Use distinct unqualified IDs. Automatic mode accepts formulae only.")
    if args.pick:
        print("Checking Homebrew packages…", flush=True)
    try:
        updates = scan(run)
    except (KeyboardInterrupt, EOFError):
        raise Stop("Scan interrupted. Nothing updated.") from None
    if args.auto:
        keys = [key for key in args.auto if key in updates and not updates[key].held]
        return apply(keys, updates, run) if keys else "No eligible allowlisted updates."
    if args.apply:
        return apply(args.apply, updates, run)
    if args.pick and updates:
        try:
            keys = pick(updates, ask)
        except (KeyboardInterrupt, EOFError):
            return "Cancelled. Nothing updated."
        if keys is None:
            return "All updates are review only."
        return apply(keys, updates, run) if keys else "Cancelled. Nothing updated."
    return "\n".join(item.label() for item in updates.values()) or "No Homebrew updates reported."


def check_mode(info, uid, admin_gid, directory):
    mode = info.st_mode
    if directory:
        # Homebrew commonly shares bin with the macOS admin group.
        trusted = (stat.S_ISDIR(mode) and info.st_uid in (0, uid)
                   and not mode & 0o002 and (not mode & 0o020 or info.st_gid == admin_gid))
    else:
        trusted = (stat.S_ISREG(mode) and info.st_uid == uid
                   and mode & 0o100 and not mode & 0o6022)
    if not trusted:
        raise Stop("Check Homebrew ownership and permissions before continuing.")


def check_binary(binary, uid):
    admin_gid = grp.getgrnam("admin").gr_gid
    resolved = binary.resolve(strict=True)
    intel_link = (binary == Path("/usr/local/bin/brew")
                  and resolved == Path("/usr/local/Homebrew/bin/brew"))
    if resolved != binary and not intel_link:
        raise Stop("Unexpected Homebrew location.")
    if intel_link:
        link = binary.lstat()
        if not stat.S_ISLNK(link.st_mode) or link.st_uid not in (0, uid):
            raise Stop("Unexpected Homebrew link ownership.")
    for parent in set(binary.parents) | set(resolved.parents):
        check_mode(parent.lstat(), uid, admin_gid, True)
    check_mode(resolved.lstat(), uid, admin_gid, False)


def stop_group(proc):
    # Give the entire group time to clean up, even if its leader exits first.
    previous = {sig: signal.signal(sig, signal.SIG_IGN)
                for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)}
    try:
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
            time.sleep(2)
        # A dead leader can cause EPERM on macOS. Reap it before retrying survivors.
        proc.poll()
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
    finally:
        try:
            with suppress(subprocess.TimeoutExpired, PermissionError):
                proc.wait(timeout=5)
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)


class UpgradeFailure(Stop):
    """A single Homebrew command failed with an ordinary nonzero status."""

    @classmethod
    def from_output(cls, stderr, code, name):
        failure = cls(upgrade_reason(stderr, code))
        # Only the named formula's own diagnostic can propose a dependency.
        pattern = (r"^Error: You must `brew unpin (" + TOKEN + r"(?: " + TOKEN + r")*)` as installing "
                   + re.escape(name) + r" requires the latest version of pinned dependencies\.$")
        matches = re.findall(pattern, stderr, re.M)
        failure.blockers = matches[0].split() if len(matches) == 1 else []
        return failure


def upgrade_reason(stderr, code):
    # Never forward raw diagnostics, paths, URLs or command suggestions.
    match = re.search(r"brew unpin (" + TOKEN + r"(?: " + TOKEN + r")*)`", stderr)
    if match and "pinned dependencies" in stderr:
        return "Pinned dependencies: " + ", ".join(match[1].split()) + ". Pins left unchanged."
    diagnostic = stderr.lower()
    for phrase, message in [
        ("invalid option: --no-quit", "Run brew update and check again with Homebrew 5.1.14 or newer."),
        ("checksum mismatch", "Checksum verification failed. Do not bypass it."),
        ("does not have a sha256 checksum", "A required checksum is missing."),
        ("sudo: a terminal is required", "This installer requires an interactive terminal."),
        ("no checksum", "A required checksum is missing."),
        ("no space left on device", "Free up disk space before retrying."),
        ("already an app at", "An existing app is in the way. Check its source before replacing it."),
        ("is currently running", "Save your work and close the running app before retrying."),
        ("is still running", "Save your work and close the running app before retrying."),
        ("please quit", "Save your work and close the running app before retrying."),
        ("xcode license", "Open Xcode and review its license before retrying."),
        ("could not resolve host", "Check your network and DNS settings, then retry."),
        ("couldn't resolve host", "Check your network and DNS settings, then retry."),
        ("ssl certificate", "Check the network and system clock. Keep certificate checks enabled."),
        ("certificate verify failed", "Check the network and system clock. Keep certificate checks enabled."),
        ("ssl connect error", "Secure connection failed. Check the network and system clock."),
        ("failed to download", "Download failed. Check your connection."),
        ("operation not permitted", "macOS denied access. For apps, check Privacy & Security → App Management. Verify the request before granting access."),
        ("permission denied", "Homebrew could not access a required file."),
        ("already locked", "Another Homebrew operation is using this package."),
    ]:
        if phrase in diagnostic:
            return message
    return f"Homebrew upgrade failed (exit {code}). Check Homebrew before retrying."


def progress(key, stage, rate=None, *, detail=""):
    event = dict(stage=stage)
    if key is not None:
        event["key"] = key
    if detail:
        event["detail"] = detail
    if rate:
        event["rate"] = rate
    print(json.dumps(event), flush=True)


def download_sizes(group):
    # Observe only writable partial files in this isolated Homebrew group.
    try:
        data = subprocess.check_output(
            ["/usr/sbin/lsof", "-nP", "-a", "-g", str(group), "-d", "0-999", "-s", "-F0ftaisn"],
            env={}, cwd="/", stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1)
    except (OSError, subprocess.SubprocessError):
        return None
    sizes = {}
    for record in data.split(b"\n"):
        fields = {f[:1]: f[1:] for f in record.split(b"\0") if f}
        size = fields.get(b"s", b"")
        if (fields.get(b"a") in (b"w", b"u") and fields.get(b"t") == b"REG"
                and fields.get(b"n", b"").endswith(b".incomplete")
                and b"i" in fields and size.isdigit() and len(size) <= 19):
            sizes[fields[b"i"]] = int(size)
    return sizes


def monitor(proc, timeout, key):
    # Wait for Homebrew itself. A detached helper can keep stderr open indefinitely.
    tail = bytearray()
    limit = 64 * 1024
    fd = proc.stderr.fileno() if proc.stderr else None
    reader = select.poll()
    if fd is not None:
        os.set_blocking(fd, False)
        reader.register(fd, select.POLLIN)

    def read_chunk():
        chunk = os.read(fd, limit)
        tail.extend(chunk)
        del tail[:-limit]
        return bool(chunk)

    previous = {}
    last = last_probe = time.monotonic()
    deadline = last + timeout
    while proc.poll() is None:
        now = time.monotonic()
        if now >= deadline:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        if not key or now - last_probe < 0.7:
            delay = min(0.1, deadline - now)
            if fd is None:
                with suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=delay)
            elif reader.poll(max(1, int(delay * 1000))):
                if not read_chunk():
                    fd = None
            continue
        sizes = download_sizes(proc.pid)
        now = last_probe = time.monotonic()
        if sizes is None:
            if previous:
                progress(key, "Downloading")
            continue
        if sizes:
            # Ignore bytes already present when a download first appears.
            delta = sum(max(0, sizes[i] - previous[i]) for i in sizes.keys() & previous.keys())
            progress(key, "Downloading", round(delta / (now - last)) if now > last else None)
        elif previous:
            progress(key, "Installing")
        previous, last = sizes, now

    # Drain remaining buffered diagnostics without waiting on descendants.
    if fd is not None and proc.returncode:
        with suppress(BlockingIOError):
            for _ in range(4):
                if not read_chunk():
                    break
    return tail.decode("utf-8", errors="replace")


def execute(command, env, timeout, key=None):
    output = subprocess.PIPE if command[1] in ("outdated", "--version", "list", "uses", "info") else subprocess.DEVNULL
    diagnostic = subprocess.PIPE if command[1] == "upgrade" else subprocess.DEVNULL
    proc = subprocess.Popen(command, env=env, cwd="/", start_new_session=True,
                            stdin=subprocess.DEVNULL, stderr=diagnostic,
                            stdout=output, text=True, encoding="utf-8",
                            errors="replace" if command[1] == "upgrade" else "strict")
    try:
        if key or command[1] == "upgrade":
            stdout, stderr = None, monitor(proc, timeout, key)
        else:
            stdout, stderr = proc.communicate(timeout=timeout)
    except (KeyboardInterrupt, subprocess.TimeoutExpired, OSError, UnicodeError):
        stop_group(proc)
        raise
    finally:
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()
    # A named brew outdated query returns 1 when its package is outdated.
    # Accept that status only with a matching, single-item JSON report.
    if proc.returncode == 1 and command[1] == "outdated" and command[-2] == "--":
        group = {"--formula": "formulae", "--cask": "casks"}.get(command[-3])
        try:
            row, = json.loads(stdout)[group]
            if row["name"] == command[-1]:
                return stdout
        except (KeyError, ValueError, TypeError, RecursionError):
            raise Stop("Could not verify the selected Homebrew package.") from None
    if proc.returncode:
        if command[1] == "upgrade" and proc.returncode > 0:
            raise UpgradeFailure.from_output(stderr or "", proc.returncode, command[-1])
        raise Stop(f"Homebrew {command[1]} failed (exit {proc.returncode}). Check Homebrew before retrying.")
    return stdout


def preflight():
    uid = os.geteuid()
    if sys.platform != "darwin" or uid == 0 or os.getuid() != uid:
        raise Stop("Run as a standard user on macOS.")
    try:
        machine = os.uname().machine
        if machine == "x86_64":
            translated = subprocess.check_output(
                ["/usr/sbin/sysctl", "-in", "sysctl.proc_translated"], env={}, cwd="/",
                stderr=subprocess.DEVNULL, text=True, timeout=5).strip()
            if translated == "1":
                raise Stop("Quit Rosetta and reopen Terminal or Update Desk in native Apple silicon mode.")
            if translated not in ("", "0"):
                raise Stop("Could not verify the Mac architecture.")
        prefix = {"arm64": "/opt/homebrew", "x86_64": "/usr/local"}[machine]
        binary = Path(prefix) / "bin/brew"
        try:
            check_binary(binary, uid)
        except FileNotFoundError:
            raise Stop("Homebrew is required in its standard location. See https://brew.sh/.") from None
        account = pwd.getpwuid(uid)
        temp = subprocess.check_output(
            ["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], env={}, cwd="/",
            stderr=subprocess.DEVNULL, text=True, timeout=5).strip()
        if not os.path.isabs(temp):
            raise Stop("Cannot locate the account temporary directory.")
        env = dict(TMPDIR=temp, HOME=account.pw_dir, USER=account.pw_name, LOGNAME=account.pw_name,
                   PATH="/usr/bin:/bin:/usr/sbin:/sbin", LC_ALL="en_US.UTF-8")
        return binary, env
    except (OSError, RuntimeError, KeyError, subprocess.SubprocessError, UnicodeError):
        raise Stop("Cannot verify your account or Homebrew installation. Check access and ownership.") from None


def brew(args, track=False):
    binary, env = preflight()
    env["PATH"] += ":" + str(binary.parent)
    env.update(HOMEBREW_NO_AUTO_UPDATE="1", HOMEBREW_NO_ANALYTICS="1",
               HOMEBREW_NO_INSTALL_CLEANUP="1", HOMEBREW_NO_ENV_HINTS="1")
    try:
        installing = args[0] == "upgrade" and "--dry-run" not in args
        if track and installing:
            kind = "formula" if "--formula" in args else "cask"
            return execute([str(binary), *args], env, 1800, kind + ":" + args[-1])
        return execute([str(binary), *args], env, 1800 if installing else 120)
    except subprocess.TimeoutExpired:
        if args[0] != "upgrade":
            raise Stop("Homebrew check timed out. Try again after checking Homebrew.") from None
        raise Stop(f"Homebrew {args[0]} timed out. Check active installers before retrying.") from None
    except (OSError, UnicodeError, subprocess.SubprocessError):
        if args[0] != "upgrade":
            raise Stop("Homebrew check failed. Check Homebrew before retrying.") from None
        raise Stop(f"Homebrew {args[0]} failed. Check active installers before retrying.") from None


def window_batch(keys, current, run, *, greedy=False, skip=(), resolved=()):
    if len(set(keys)) != len(keys) or any(current[key].held for key in keys):
        raise Stop("Choose distinct eligible updates.")
    results = []
    stop_reason = None
    for key in sorted(keys, key=lambda k: k.startswith("cask:")):
        kind, name = key.split(":", 1)
        flags = ["--formula"] if kind == "formula" else [
            "--cask", "--require-sha", "--no-quit"]
        if greedy and kind == "cask":
            flags.append("--greedy")
        args = [*flags, "--", name]
        result = dict(key=key, status="Skipped", detail="Batch stopped before this item.")
        results.append(result)
        if key in skip:
            result["detail"] = "Skipped by choice. Dependency pins left unchanged."
            progress(key, "Skipped", detail=result["detail"])
            continue
        if stop_reason:
            progress(key, "Skipped", detail=result["detail"])
            continue
        started = False
        try:
            progress(key, "Checking")
            blocked = None
            try:
                run(["upgrade", "--dry-run", *args])
            except UpgradeFailure as error:
                blocked = str(error)
            # Even a rejected dry run can mean an earlier item updated this dependency.
            # Keep the version check immediately before the actual upgrade.
            fresh = scan(run, greedy=greedy, only=key).get(key)
            if fresh is None:
                if key in resolved:
                    # Updating a runtime can upgrade its dependents before their turns.
                    target = current[key].target
                    if installed_version(run, name, keg_only_target=target) == target:
                        result.update(status="Pending", detail="Verified the selected version after a dependency update.")
                    else:
                        result.update(status="Unverified", detail="Could not confirm the selected version after a dependency update.")
                    continue
                result["detail"] = ("No longer listed as outdated. Homebrew may have updated "
                                    "it as a dependency.")
                continue
            if fresh != current[key]:
                result["detail"] = "Version or eligibility changed. Review again."
                continue
            if blocked is not None:
                result["detail"] = blocked
                continue
            progress(key, "Installing")
            started = True
            run(["upgrade", *args])
            result.update(status="Pending", detail="")
        except KeyboardInterrupt:
            detail = ("Update interrupted. Check for partial changes." if started
                      else "Stopped during the pre-install check.")
            result.update(status="Interrupted", detail=detail)
            raise
        except UpgradeFailure as error:
            result.update(status="Failed" if started else "Skipped", detail=str(error))
        except Stop as error:
            # Stop on timeouts, trust failures or a report we cannot verify.
            result.update(status="Failed", detail=str(error))
            stop_reason = str(error)
        finally:
            progress(key, result["status"], detail=result["detail"])

    remaining = None
    if stop_reason is None:
        print("Checking results…", flush=True)
        try:
            remaining = scan(run, greedy=greedy)
        except Stop as error:
            stop_reason = str(error)

    for result in results:
        if result["status"] != "Pending":
            continue
        if remaining is None:
            result.update(status="Unverified", detail="Verification interrupted. Check active installers before rescanning.")
        elif result["key"] in remaining:
            result.update(status="Unverified", detail="Still reported outdated. Check again.")
        else:
            result.update(status="Updated", detail=result["detail"] or "No longer reported outdated by Homebrew.")
        progress(result["key"], result["status"], detail=result["detail"])
    inventory = None if remaining is None else [item.window_row() for item in remaining.values()]
    return dict(results=results, inventory=inventory, error=stop_reason)


def package_names(output):
    names = output.splitlines()
    if not all(REPORT_NAME.fullmatch(name) for name in names):
        raise Stop("Could not verify the Homebrew package list.")
    return set(names)


def formula_pins(run):
    return package_names(run(["list", "--formula", "--pinned"]))


def dependency_review(keys, current, run):
    required = {}
    for key in keys:
        if key.startswith("formula:"):
            try:
                run(["upgrade", "--dry-run", "--formula", "--", key.split(":")[1]])
            except UpgradeFailure as error:
                for name in getattr(error, "blockers", []):
                    required.setdefault(name, set()).add(key)
    if not required:
        return []
    pins = formula_pins(run)
    plan = []
    for name, parents in sorted(required.items()):
        item = current.get("formula:" + name)
        if name not in pins or not item or not item.held or item.reason != PIN_REASON:
            continue
        active = installed_version(run, name)
        if active not in item.versions:
            continue
        affected = package_names(run(["uses", "--installed", "--recursive", "--", name]))
        if not all(key.split(":")[1] in affected for key in parents):
            continue
        plan.append(dict(name=name, installed=active, target=item.target,
                         affected=sorted(affected), requiredBy=sorted(parents)))
    # Never unlock only some of a tool's blockers. Other fully verified tools
    # can still use a shared dependency.
    excluded = required.keys() - {item["name"] for item in plan}
    unsupported = {key for name in excluded for key in required[name]}
    for item in plan:
        item["requiredBy"] = sorted(set(item["requiredBy"]) - unsupported)
    return [item for item in plan if item["requiredBy"]]


def installed_version(run, name, *, keg_only_target=None):
    raw = run(["info", "--json=v2", "--formula", "--", name])
    try:
        formula, = json.loads(raw)["formulae"]
        version = formula["linked_keg"]
        if formula["name"] != name or formula["tap"] != "homebrew/core":
            return None
        installed = [k["version"] for k in formula["installed"]]
        if isinstance(version, str) and version in installed:
            return version
        # Only a selected tool can be verified without a link. Pin changes always
        # require an active linked keg, even if another version is retained.
        if (keg_only_target is not None and version is None
                and formula.get("keg_only") is True and keg_only_target in installed):
            return keg_only_target
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Stop("Could not verify the installed version of " + name + ".") from None
    return None


def restore_pins(run, names, journal):
    # Try every pin even when one command fails. Never discard unverified recovery data.
    try:
        missing = set(names) - formula_pins(run)
        for name in sorted(missing):
            with suppress(Stop):
                run(["pin", "--formula", "--", name])
        if set(names) <= formula_pins(run):
            journal.unlink()
            return
    except (Stop, OSError):
        pass
    raise Stop("Could not confirm all pins for " + ", ".join(names) +
               ". Choose Check again to retry recovery before other updates.")


def resolve_dependencies(keys, current, run, greedy, plan, choice, journal):
    names = [item["name"] for item in plan]
    if not journal or not set(names) <= formula_pins(run):
        raise Stop("Pins changed or recovery is unavailable. Check again.")
    for item in plan:
        if installed_version(run, item["name"]) != item["installed"]:
            raise Stop("An installed dependency changed. Check again.")
    # Persist the exact approved set before changing any pin. A hard kill leaves
    # the same idempotent recovery operation for the next window scan.
    with tempfile.NamedTemporaryFile(dir=journal.parent, mode="w", encoding="ascii") as handle:
        json.dump(names, handle)
        handle.flush()
        os.fsync(handle.fileno())
        os.link(handle.name, journal)
    pending = True
    try:
        progress(None, "Resolving", detail="Unlocking " + ", ".join(names))
        for name in names:
            run(["unpin", "--formula", "--", name])
        if set(names) & formula_pins(run):
            raise Stop("Homebrew did not unlock all approved dependencies.")
        for item in plan:
            name = item["name"]
            active = installed_version(run, name)
            if active == item["target"]:
                continue  # An earlier dependency brought it up to date.
            fresh = scan(run, only="formula:" + name).get("formula:" + name)
            if (not fresh or fresh.held or fresh.target != item["target"]
                    or active != item["installed"] or active not in fresh.versions):
                raise Stop("The version of " + name + " changed. Check again.")
            progress(None, "Resolving", detail="Updating " + name)
            run(["upgrade", "--formula", "--", name])
        for item in plan:
            if installed_version(run, item["name"]) != item["target"]:
                raise Stop("Could not confirm the update to " + item["name"] + ".")
        if choice == "relock":
            progress(None, "Resolving", detail="Restoring and verifying pins")
            pending = False
            restore_pins(run, names, journal)
        resolved = {key for item in plan for key in item["requiredBy"]}
        batch = window_batch(keys, current, run, greedy=greedy, resolved=resolved)
        if choice == "unlock" and not batch["error"] and all(
                result["status"] == "Updated" for result in batch["results"]):
            if set(names) & formula_pins(run):
                raise Stop("Pins changed during installation. Check again.")
            journal.unlink()
            pending = False
            batch["pinNotice"] = "Left unlocked for future updates — " + ", ".join(names)
        else:
            batch["pinNotice"] = "Re-locked at installed versions — " + ", ".join(names)
        return batch
    finally:
        if pending:
            restore_pins(run, names, journal)


def state_directory():
    uid = os.getuid()
    try:
        home = Path(pwd.getpwuid(uid).pw_dir)
    except (OSError, KeyError):
        raise Stop("Cannot locate your macOS account’s home folder.") from None
    if not home.is_absolute() or not uid or uid != os.geteuid():
        raise Stop("Use a regular macOS account.")
    support = home / "Library/Application Support"
    message = "Check ownership and permissions on Library and Application Support."
    for parent in (home, support.parent, support):
        try:
            info = parent.lstat()
        except OSError:
            raise Stop(message) from None
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022:
            raise Stop(message)
    return support / "Update Desk"


@contextmanager
def pin_state(state):
    # The directory lock spans recovery, dependency work and the selected queue.
    try:
        state.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise Stop("Update Desk needs a private recovery folder in Application Support.")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Stop("Another Update Desk operation is running. Try again later.") from None
            yield state / "restore-pins.json"
        finally:
            os.close(fd)
    except OSError:
        raise Stop("Could not access Update Desk pin recovery. Check Application Support and disk space.") from None


def recover_pins(journal, run):
    info = journal.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_size > 65536):
        raise Stop("Unsafe pin recovery record. Review Homebrew pins manually.")
    try:
        names = json.loads(journal.read_bytes())
    except (ValueError, RecursionError):
        names = None
    if not isinstance(names, list) or not names or not all(
            isinstance(n, str) and re.fullmatch(TOKEN, n) for n in names):
        raise Stop("Invalid pin recovery record. Review Homebrew pins manually.")
    restore_pins(run, names, journal)
    print(json.dumps(dict(recovered=names)), flush=True)


def window_request(request, run, *, state=None):
    if state is None:
        return handle_request(request, run, None)
    with pin_state(state) as journal:
        if os.path.lexists(journal):
            if not isinstance(request, dict) or request.get("action") != "scan" or set(request) - {
                    "action", "includeSelfUpdating"} or type(request.get("includeSelfUpdating", False)) is not bool:
                raise Stop("Choose Check again to recover dependency pins first.")
            recover_pins(journal, run)
        return handle_request(request, run, journal)


def handle_request(request, run, journal):
    if not isinstance(request, dict):
        raise Stop("Unknown window request.")
    greedy = request.get("includeSelfUpdating", False)
    if type(greedy) is not bool:
        raise Stop("Unknown window request.")
    extra = request.keys() - {"action", "includeSelfUpdating"}
    if request.get("action") == "scan" and not extra:
        return [item.window_row() for item in scan(run, greedy=greedy).values()]
    if request.get("action") not in ("review", "install") or extra - {"selection", "resolution"}:
        raise Stop("Unknown window request.")
    if "resolution" in request and request["action"] != "install":
        raise Stop("Unknown window request.")
    selection = request.get("selection")
    if not isinstance(selection, list) or not selection:
        raise Stop("Choose at least one update.")
    current = scan(run, greedy=greedy)
    keys = []
    for row in selection:
        key = row.get("key") if isinstance(row, dict) else None
        if not isinstance(key, str) or key not in current or current[key].window_row() != row:
            raise Stop("The selection changed. Check again and review the new versions.")
        keys.append(key)
    if len(set(keys)) != len(keys) or any(current[key].held for key in keys):
        raise Stop("Choose distinct eligible updates.")
    if request["action"] == "review":
        return dependency_review(keys, current, run)
    if "resolution" in request:
        decision = request["resolution"]
        if (not isinstance(decision, dict) or set(decision) != {"choice", "dependencies"}
                or decision["choice"] not in ("skip", "relock", "unlock")):
            raise Stop("Unknown dependency choice.")
        plan = dependency_review(keys, current, run)
        if not plan or plan != decision["dependencies"]:
            raise Stop("The dependencies changed. Check again and review the new versions.")
        if decision["choice"] == "skip":
            blocked = {key for item in plan for key in item["requiredBy"]}
            return window_batch(keys, current, run, greedy=greedy, skip=blocked)
        return resolve_dependencies(keys, current, run, greedy, plan, decision["choice"], journal)
    return window_batch(keys, current, run, greedy=greedy)


def window_main():
    try:
        request = json.load(sys.stdin)
    except (ValueError, RecursionError):
        raise Stop("Could not read the selection.") from None
    print(json.dumps(window_request(request, lambda args: brew(args, track=True), state=state_directory())))


def interrupt(signum, frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGHUP, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    window = sys.argv[1:] == ["--window"]
    try:
        if window:
            window_main()
        elif len(sys.argv) > 1 and not any(arg in ("-h", "--help") for arg in sys.argv[1:]):
            with pin_state(state_directory()) as journal:
                if os.path.lexists(journal):
                    raise Stop("Open Update Desk and choose Check again to recover dependency pins first.")
                print(main(sys.argv[1:], brew))
        else:
            print(main(sys.argv[1:], brew))
    except (Stop, KeyboardInterrupt, EOFError) as error:
        message = (str(error) if isinstance(error, Stop) else
                   "Interrupted. Check active installers and partial changes before retrying.")
        if window:
            # Only controlled messages cross the bridge. Runtime diagnostics stay on stderr.
            print(json.dumps({"error": message}), flush=True)
            sys.exit(1)
        sys.exit(message)
