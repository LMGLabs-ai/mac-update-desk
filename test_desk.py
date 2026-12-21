import contextlib
import io
import json
import os
import pty
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

import desk


def report(name="widget", pinned=False, version="1.2"):
    row = dict(name=name, installed_versions=["1.0"], current_version=version, pinned=pinned)
    return json.dumps(dict(formulae=[row], casks=[]))


class DeskTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        capture = contextlib.redirect_stdout(self.output)
        capture.__enter__()
        self.addCleanup(capture.__exit__, None, None, None)

    def test_default_only_scans(self):
        calls = []

        def run(args):
            calls.append(args)
            return report()

        self.assertIn("formula:widget  1.0 → 1.2", desk.main([], run))
        self.assertEqual(calls, [["outdated", "--json=v2", "--greedy"]])

    def test_invalid_inventory_stops_before_any_upgrade(self):
        for raw in [report("--all"), report("a\nb"), report(version="1\x1b"),
                    report(pinned=None), "{}", "not json", '{"formulae":[],"casks":{}}']:
            with self.subTest(raw=raw), self.assertRaises(desk.Stop):
                desk.main([], lambda args: raw)

    def test_batch_rechecks_then_upgrades_and_verifies(self):
        calls = []
        responses = iter([report(), report(), "", '{"formulae":[],"casks":[]}'])

        def run(args):
            calls.append(args)
            return next(responses)

        result = desk.main(["--apply", "formula:widget"], run)
        self.assertIn("no longer outdated", result)
        self.assertEqual([args for args in calls if args[0] != "outdated"],
                         [["upgrade", "--formula", "--", "widget"]])

    def test_no_partial_batch_on_invalid_or_changed_selection(self):
        for name, initial, fresh in [
            ("widget", report(pinned=True), report()),
            ("widget", report(), report(version="2")),
            ("widget", report(), report(pinned=True)),
            ("org/tap/widget", report("org/tap/widget"), report()),
            ("--all", report(), report()),
            ("widget", report(), report()),
        ]:
            responses = iter([initial, fresh])

            def run(args):
                self.assertEqual(args[0], "outdated")
                return next(responses)

            keys = ["formula:" + name]
            if name == "widget" and initial == fresh:
                keys.append("formula:missing")
            with self.assertRaises(desk.Stop):
                desk.main(["--apply", *keys], run)

    def test_cancelled_picker_only_scans(self):
        calls = []
        result = desk.main(["--pick"], lambda args: calls.append(args) or report(),
                           ask=lambda prompt: "")
        self.assertEqual(len(calls), 1)
        self.assertIn("Cancelled", result)

    def test_recurring_allowlist_skips_current_and_held(self):
        calls = []
        rows = json.loads(report())
        rows["formulae"].append(json.loads(report("fixed", True))["formulae"][0])
        responses = iter([json.dumps(rows), json.dumps(rows), "", report("fixed", True)])

        def run(args):
            calls.append(args)
            return next(responses)

        desk.main(["--auto", "formula:absent", "formula:fixed", "formula:widget"], run)
        self.assertEqual(calls[2], ["upgrade", "--formula", "--", "widget"])

    def test_cask_uses_checksum_and_no_quit(self):
        rows = json.loads(report())
        rows["casks"], rows["formulae"] = rows["formulae"], []
        calls = []

        def run(args):
            calls.append(args)
            return json.dumps(rows)

        with self.assertRaisesRegex(desk.Stop, "still reported"):
            desk.main(["--apply", "cask:widget"], run)
        self.assertEqual(calls[2], ["upgrade", "--cask", "--greedy", "--require-sha", "--no-quit", "--", "widget"])

    def test_auto_cannot_target_casks_or_options(self):
        for key in ["cask:widget", "formula:--all", "formula:org/tap/tool"]:
            with self.assertRaises(desk.Stop):
                desk.main(["--auto", key], lambda args: self.fail("unexpected command"))

    def test_no_updates_is_a_noop_for_automation(self):
        calls = []
        desk.main(["--auto", "formula:widget"], lambda args: calls.append(args) or report(pinned=True))
        self.assertEqual(len(calls), 1)

    def test_upgrade_failure_stops_without_claiming_success(self):
        def run(args):
            if args[0] == "upgrade":
                raise desk.Stop("failed")
            return report()

        with self.assertRaisesRegex(desk.Stop, "failed"):
            desk.main(["--apply", "formula:widget"], run)

    def test_unstable_versions_are_held(self):
        for installed, target in [("HEAD-abc", "2"), ("1", "HEAD-abc"), ("1", "latest"),
                                  ("1", "1"), ("1", "2 beta"), ("1", "HEAD")]:
            data = json.loads(report(version=target))
            data["formulae"][0]["installed_versions"] = [installed]
            self.assertIn("review only", desk.main([], lambda _: json.dumps(data)))

    def test_unusual_tap_and_missing_cask_pin_are_held(self):
        data = json.loads(report("Team/Tap/Widget"))
        data["casks"] = [dict(name="app", installed_versions=["1"], current_version="2")]
        self.assertEqual(desk.main([], lambda a: "Homebrew 5.0.0" if a == ["--version"] else json.dumps(data)).count("review only"), 2)

    def test_duplicate_inventory(self):
        data = json.loads(report())
        data["formulae"] *= 2
        with self.assertRaises(desk.Stop):
            desk.main([], lambda _: json.dumps(data))

    def test_reject_bad_inputs_before_scanning(self):
        for mode in ["--apply", "--auto"]:
            for ids in [["formula:widget"] * 2, ["formula:--all"], ["formula:org/tap/widget"]]:
                with self.assertRaises(desk.Stop):
                    desk.main([mode, *ids], lambda _: self.fail("unexpected scan"))

    def test_picker_all_held(self):
        result = desk.main(["--pick"], lambda _: report(pinned=True), lambda _: self.fail("prompt"))
        self.assertIn("review only", result)

    def test_picker_invalid_and_duplicate_before_confirmation(self):
        for answer in ["1 1", "0", "2", "x", "1,,2"]:
            answers = iter([answer] * 3)
            with self.assertRaises(desk.Stop):
                desk.main(["--pick"], lambda _: report(), lambda _: next(answers))

    def test_mixed_picker(self):
        data = json.loads(report())
        data["casks"] = [dict(name="app", installed_versions=["1"], current_version="2", pinned=False)]
        raw = json.dumps(data)
        for confirm in ["UPDATE", "no"]:
            calls = []
            answers = iter(["2, 1", confirm])
            responses = iter([raw, raw, "", raw, "", '{"formulae":[],"casks":[]}'])
            desk.main(["--pick"], lambda args: calls.append(args[0]) or next(responses),
                      lambda _: next(answers))
            self.assertEqual(calls, ["outdated", "outdated", "upgrade", "outdated", "upgrade", "outdated"]
                             if confirm == "UPDATE" else ["outdated"])

    def test_mixed_failure_and_progress(self):
        data = json.loads(report())
        data["casks"] = [dict(name="app", installed_versions=["1"], current_version="2", pinned=False)]
        def run(args):
            if "--cask" in args:
                raise desk.Stop("failed")
            return json.dumps(data)
        with self.assertRaisesRegex(desk.Stop, "cask phase.*Earlier upgrades"):
            desk.main(["--apply", "formula:widget", "cask:app"], run)
        self.assertIn("Updating 1 formula", self.output.getvalue())
        self.assertIn("Updating 1 cask", self.output.getvalue())

    def test_incompatible_modes(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            desk.main(["--pick", "--auto", "formula:app"], lambda _: self.fail("scan"))

    @patch("desk.subprocess.check_output", return_value="/tmp/example")
    def test_preflight_and_environment(self, getconf):
        getconf.side_effect = lambda args, **kw: "" if args[0] == "/usr/sbin/sysctl" else getconf.return_value
        for machine, expected in [("arm64", "/opt/homebrew"), ("x86_64", "/usr/local")]:
            with patch("desk.sys.platform", "darwin"), patch("desk.os.getuid", return_value=501), \
                    patch("desk.os.geteuid", return_value=501), patch("desk.os.uname") as uname, \
                    patch("desk.check_binary") as check, patch("desk.pwd.getpwuid") as account, \
                    patch.dict(os.environ, {"HOME": "/wrong", "EXTRA": "ignore"}), \
                    patch("desk.execute", return_value="ok") as execute:
                uname.return_value.machine = machine
                account.return_value.pw_dir = "/home/example"
                account.return_value.pw_name = "example"
                self.assertEqual(desk.brew(["outdated"]), "ok")
                command, env, timeout = execute.call_args.args
                self.assertEqual(command, [expected + "/bin/brew", "outdated"])
                self.assertEqual(timeout, 120)
                self.assertEqual(env["HOME"], "/home/example")
                self.assertEqual(env["TMPDIR"], "/tmp/example")
                self.assertNotIn("EXTRA", env)
                execute.side_effect = subprocess.TimeoutExpired("test", 1800)
                with self.assertRaisesRegex(desk.Stop, "timed out"):
                    desk.brew(["upgrade"])
                self.assertEqual(execute.call_args.args[2], 1800)
                getconf.return_value = "relative"
                with self.assertRaisesRegex(desk.Stop, "temporary directory"):
                    desk.brew(["outdated"])
                getconf.return_value = "/tmp/example"
                check.side_effect = PermissionError()
                with self.assertRaises(desk.Stop):
                    desk.brew(["upgrade"])

    def test_refuse_root_and_non_mac(self):
        for platform, uid in [("linux", 501), ("darwin", 0)]:
            with patch("desk.sys.platform", platform), patch("desk.os.geteuid", return_value=uid), \
                    self.assertRaises(desk.Stop):
                desk.brew(["outdated"])

    def test_reject_mismatched_accounts(self):
        with patch("desk.sys.platform", "darwin"), patch("desk.os.getuid", return_value=501), \
                patch("desk.os.geteuid", return_value=502), self.assertRaises(desk.Stop):
            desk.brew(["outdated"])

    def test_unsafe_modes(self):
        for mode, directory in [(0o777, True), (0o775, False), (0o775, True), (0o644, False)]:
            info = SimpleNamespace(st_uid=501, st_gid=999, st_mode=mode | (0o040000 if directory else 0o100000))
            with self.assertRaises(desk.Stop):
                desk.check_mode(info, 501, 80, directory)

    def test_group_cleanup(self):
        for interruption in [KeyboardInterrupt(), subprocess.TimeoutExpired("test", 1)]:
            with patch("desk.subprocess.Popen") as spawn, patch("desk.os.killpg") as kill, \
                    patch("desk.time.sleep"):
                proc = spawn.return_value
                proc.pid = 123
                proc.stderr = None
                proc.poll.side_effect = [interruption, 0]
                with self.assertRaises(type(interruption)):
                    desk.execute(["test", "upgrade"], {}, 1)
                self.assertTrue(spawn.call_args.kwargs["start_new_session"])
                self.assertEqual(kill.call_args_list, [call(123, signal.SIGTERM), call(123, signal.SIGKILL)])
                proc.wait.assert_called_once()

    def test_timeout_stops_real_child_group(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "state"
            script = """
import os, signal, sys, time
from pathlib import Path
marker = Path(sys.argv[2])
if os.fork() == 0:
    def terminate(*args):
        marker.write_text("stopped")
        os._exit(0)
    signal.signal(signal.SIGTERM, terminate)
    marker.write_text("ready")
time.sleep(12)
"""
            stub = Path(folder) / "upgrade-fixture"
            stub.write_text("#!/usr/bin/python3 -I\n" + script)
            stub.chmod(0o700)
            with self.assertRaises(subprocess.TimeoutExpired):
                desk.execute([str(stub), "upgrade", str(marker)], {}, 3, "formula:demo")
            self.assertEqual(marker.read_text(), "stopped")

    def test_stubborn_descendant_stops_after_leader_exits(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "pid"
            script = """
import os, signal, sys, time
from pathlib import Path
if os.fork() == 0:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    Path(sys.argv[1]).write_text(str(os.getpid()))
time.sleep(12)
"""
            with self.assertRaises(subprocess.TimeoutExpired):
                desk.execute([sys.executable, "-I", "-c", script, str(marker)], {}, 3)
            pid = int(marker.read_text())
            for _ in range(20):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    return
                time.sleep(0.05)
            self.fail("descendant did not exit")

    def test_cleanup_preserves_interrupt_and_restores_handlers(self):
        before = signal.getsignal(signal.SIGINT)

        def wait(timeout):
            self.assertEqual(signal.getsignal(signal.SIGINT), signal.SIG_IGN)
            raise subprocess.TimeoutExpired("test", timeout)

        with patch("desk.subprocess.Popen") as spawn, patch("desk.time.sleep"), \
                patch("desk.os.killpg", side_effect=[None, PermissionError()]):
            proc = spawn.return_value
            proc.stderr = None
            proc.poll.side_effect = [KeyboardInterrupt(), 0]
            proc.wait.side_effect = wait
            with self.assertRaises(KeyboardInterrupt):
                desk.execute(["test", "upgrade"], {}, 1)
            proc.wait.assert_called_once()
        self.assertEqual(signal.getsignal(signal.SIGINT), before)

    def test_cleanup_retries_group_after_denied_termination(self):
        with patch("desk.subprocess.Popen") as spawn, patch("desk.os.killpg",
                side_effect=[PermissionError(), None]) as kill:
            proc = spawn.return_value
            proc.pid = 123
            desk.stop_group(proc)
            proc.poll.assert_called_once()
            self.assertEqual(kill.call_args_list, [call(123, signal.SIGTERM), call(123, signal.SIGKILL)])
            proc.wait.assert_called_once_with(timeout=5)

    def test_precheck_does_not_warn_about_partial_changes(self):
        responses = iter([report(), report(version="3")])
        with self.assertRaisesRegex(desk.Stop, "Selection changed") as error:
            desk.main(["--apply", "formula:widget"], lambda _: next(responses))
        self.assertNotIn("partial", str(error.exception))

    def test_interruption_before_first_upgrade_is_distinct_from_active_upgrade(self):
        for mode in ("--pick", "--apply", "--auto"):
            with self.subTest(mode=mode):
                args = [mode] if mode == "--pick" else [mode, "formula:widget"]
                answers = iter(["1", "UPDATE"])
                calls = []

                def interrupt_recheck(command):
                    calls.append(command[0])
                    if len(calls) == 1:
                        return report()
                    raise KeyboardInterrupt

                with self.assertRaisesRegex(desk.Stop, "before any upgrades started"):
                    desk.main(args, interrupt_recheck, lambda _: next(answers))
                self.assertEqual(calls, ["outdated", "outdated"])

        def interrupt_install(command):
            if command[0] == "upgrade":
                raise KeyboardInterrupt
            return report()

        with self.assertRaises(KeyboardInterrupt):
            desk.main(["--apply", "formula:widget"], interrupt_install)

    def test_picker_retry_and_cancel(self):
        data = json.loads(report())
        data["formulae"].append(json.loads(report("fixed", True))["formulae"][0])
        answers = iter(["2", "1", "no"])
        calls = []
        result = desk.main(["--pick"], lambda args: calls.append(args) or json.dumps(data),
                           lambda _: next(answers))
        self.assertIn("Cancelled", result)
        self.assertIn("Checking Homebrew", self.output.getvalue())
        self.assertIn("Selection includes", self.output.getvalue())
        self.assertEqual(len(calls), 1)

    def test_binary_paths(self):
        arm = Path("/opt/homebrew/bin/brew")
        intel = Path("/usr/local/bin/brew")
        target = Path("/usr/local/Homebrew/bin/brew")
        for binary, resolved, link_uid, bad in [
            (arm, arm, None, None), (intel, target, 501, None), (intel, target, 0, None),
            (arm, target, None, "target"), (intel, target, 502, "link"),
            (arm, arm, None, "parent"), (intel, target, 501, "resolved parent"),
        ]:
            def metadata(path):
                if path == resolved:
                    return SimpleNamespace(st_uid=501, st_gid=80, st_mode=0o100755)
                if path == intel:
                    return SimpleNamespace(st_uid=link_uid, st_gid=80, st_mode=0o120777)
                if bad == "resolved parent" and path == resolved.parent:
                    return SimpleNamespace(st_uid=501, st_gid=80, st_mode=0o040777)
                if path == binary.parent:
                    return SimpleNamespace(st_uid=501, st_gid=80,
                                           st_mode=0o120777 if bad == "parent" else 0o040775)
                return SimpleNamespace(st_uid=0, st_gid=0, st_mode=0o040755)

            with self.subTest(binary=binary, resolved=resolved, uid=link_uid, bad=bad), \
                    patch("desk.grp.getgrnam", return_value=SimpleNamespace(gr_gid=80)), \
                    patch.object(Path, "resolve", return_value=resolved), patch.object(Path, "lstat", metadata):
                if bad:
                    with self.assertRaises(desk.Stop):
                        desk.check_binary(binary, 501)
                else:
                    desk.check_binary(binary, 501)

    def test_binary_rejects_special_files_and_wrong_owners(self):
        for mode, owner in [(0o104755, 501), (0o102755, 501), (0o100755, 502), (0o120777, 501)]:
            with self.assertRaises(desk.Stop):
                desk.check_mode(SimpleNamespace(st_mode=mode, st_uid=owner), 501, 80, False)

    def test_named_outdated_exit_one_requires_matching_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "brew"
            binary.write_text('#!/bin/sh\nprintf "%s" "$REPORT"\nexit 1\n')
            binary.chmod(0o700)
            command = [str(binary), "outdated", "--json=v2", "--formula", "--", "widget"]
            self.assertEqual(desk.execute(command, {"REPORT": report()}, 5), report())
            for raw in ("invalid", report("unrelated"), '{"formulae":[],"casks":[]}'):
                with self.subTest(raw=raw), self.assertRaises(desk.Stop):
                    desk.execute(command, {"REPORT": raw}, 5)
            with self.assertRaises(desk.Stop):
                desk.execute(command[:3], {"REPORT": report()}, 5)

    def test_execute_result(self):
        self.assertEqual(desk.execute(["/bin/echo", "outdated"], {}, 5), "outdated\n")
        with self.assertRaisesRegex(desk.Stop, "exit 1"):
            desk.execute(["/usr/bin/false", "upgrade"], {}, 5)

    def test_mixed_change_and_failed_verification(self):
        data = json.loads(report())
        data["casks"] = [dict(name="app", installed_versions=["1"], current_version="2", pinned=False)]
        raw = json.dumps(data)
        for last, message in [(["cask:app"], "Earlier upgrades"), ([], "verification failed")]:
            responses = iter([raw, raw, "", report() if last else "{}"])
            with self.assertRaisesRegex(desk.Stop, message):
                desk.main(["--apply", "formula:widget", *last], lambda _: next(responses))

    def test_directory_exemptions_do_not_extend_to_executables(self):
        for mode, uid, gid, directory in [
            (0o100775, 501, 80, False),
            (0o100755, 0, 0, False),
            (0o040755, 502, 80, True),
        ]:
            info = SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid)
            with self.subTest(info=info), self.assertRaises(desk.Stop):
                desk.check_mode(info, 501, 80, directory)

    @unittest.skipUnless(sys.platform == "darwin", "macOS launcher")
    def test_launcher_pauses_after_ctrl_c_and_preserves_status(self):
        with tempfile.TemporaryDirectory() as folder:
            launcher = Path(folder) / "Update Desk.command"
            launcher.write_bytes(Path(__file__).with_name(launcher.name).read_bytes())
            for status in (0, 1):
                # Signal only this isolated launcher session, with no Homebrew calls.
                (Path(folder) / "desk.py").write_text(f"""
import os, signal, sys
assert os.getpgrp() == os.getppid()
# Apple's launcher may set its own SDK paths.
for key in ("SDKROOT", "DEVELOPER_DIR", "TOOLCHAINS", "SWIFT_EXEC"):
    assert os.environ.get(key) not in ("/invalid", "invalid")
try:
    os.killpg(os.getpgrp(), signal.SIGINT)
except KeyboardInterrupt:
    sys.exit({status})
sys.exit(99)
""")
                with self.subTest(status=status), contextlib.ExitStack() as stack:
                    master, slave = pty.openpty()
                    stack.callback(os.close, master)
                    stack.callback(os.close, slave)
                    proc = stack.enter_context(subprocess.Popen(
                        ["/bin/zsh", "-f", str(launcher)], start_new_session=True,
                        env=dict(os.environ, SDKROOT="/invalid", DEVELOPER_DIR="/invalid",
                                 TOOLCHAINS="invalid", SWIFT_EXEC="/invalid"),
                        stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
                    output = bytearray()
                    deadline = time.monotonic() + 5
                    try:
                        while b"Press Return to close." not in output:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0 or not select.select([proc.stdout], [], [], remaining)[0]:
                                self.fail(f"Closing prompt timed out: {output!r}")
                            chunk = os.read(proc.stdout.fileno(), 4096)
                            self.assertTrue(chunk, f"Launcher closed before prompt: {output!r}")
                            output.extend(chunk)
                        # A launcher that only prints the prompt must fail this test.
                        with self.assertRaises(subprocess.TimeoutExpired):
                            proc.wait(timeout=0.2)
                        os.write(master, b"\n")
                        proc.communicate(timeout=5)
                    finally:
                        if proc.returncode is None:
                            with contextlib.suppress(ProcessLookupError):
                                try:
                                    os.killpg(proc.pid, signal.SIGKILL)
                                except PermissionError:
                                    # macOS can return EPERM for a zombie-only group.
                                    if proc.poll() is None:
                                        raise
                    self.assertEqual(proc.returncode, status, output)

    def test_window_review_matches_scan(self):
        rows = desk.window_request({"action": "scan"}, lambda _: report())
        self.assertEqual(rows, [dict(key="formula:widget", installed="1.0",
                                     target="1.2", held=False, reason="")])
        for selection in [[], rows * 2, [dict(rows[0], target="2")], [dict(rows[0], installed="0")]]:
            with self.assertRaises(desk.Stop):
                desk.window_request({"action": "install", "selection": selection}, lambda _: report())
        calls = []
        answers = iter([report(), "", report(), "", '{"formulae":[],"casks":[]}'])
        desk.window_request({"action": "install", "selection": rows},
                            lambda args: calls.append(args) or next(answers))
        self.assertEqual(calls[1], ["upgrade", "--dry-run", "--formula", "--", "widget"])
        self.assertEqual(calls[3], ["upgrade", "--formula", "--", "widget"])

    def test_window_holds_are_enforced(self):
        rows = desk.window_request({"action": "scan"}, lambda _: report(pinned=True))
        self.assertIn("pinned", rows[0]["reason"])
        with self.assertRaises(desk.Stop):
            desk.window_request({"action": "install", "selection": rows}, lambda _: report(pinned=True))

    def test_window_batch_isolates_pins_failures_and_success(self):
        names = ["blocked", "broken", "widget", "app"]
        data = json.loads(report())
        data["formulae"] = [json.loads(report(n))["formulae"][0] for n in names[:3]]
        data["casks"] = [json.loads(report("app"))["formulae"][0]]
        installed = []

        def run(args):
            if args[0] == "outdated":
                return json.dumps(data)
            name = args[-1]
            if "--dry-run" in args:
                if name == "blocked":
                    raise desk.UpgradeFailure("Pinned dependencies: node, deno.")
                return ""
            installed.append(name)
            if name == "broken":
                raise desk.UpgradeFailure("Download failed.")
            group = "casks" if name == "app" else "formulae"
            data[group] = [row for row in data[group] if row["name"] != name]
            return ""

        rows = desk.window_request({"action": "scan"}, run)
        result = desk.window_request({"action": "install", "selection": rows}, run)["results"]
        self.assertEqual(installed, ["broken", "widget", "app"])
        self.assertEqual([r["status"] for r in result], ["Skipped", "Failed", "Updated", "Updated"])
        self.assertIn("node", result[0]["detail"])

    def test_safe_pin_message(self):
        raw = "private paths\nError: You must `brew unpin node deno` as installing summarize requires the latest version of pinned dependencies."
        self.assertEqual(desk.upgrade_reason(raw, 1), "Pinned dependencies: node, deno. Pins left unchanged.")
        self.assertNotIn("private", desk.upgrade_reason("private paths", 1))

    def test_window_stops_after_timeout(self):
        data = json.loads(report())
        data["formulae"].append(json.loads(report("later"))["formulae"][0])
        rows = desk.window_request({"action": "scan"}, lambda _: json.dumps(data))
        calls = []

        def run(args):
            if args[0] == "outdated":
                return json.dumps(data)
            calls.append(args[-1])
            if "--dry-run" not in args:
                raise desk.Stop("Timed out.")

        result = desk.window_request({"action": "install", "selection": rows}, run)["results"]
        events = [json.loads(line) for line in self.output.getvalue().splitlines() if line.startswith("{")]
        self.assertEqual([(e["key"], e["stage"]) for e in events], [
            ("formula:widget", "Checking"), ("formula:widget", "Installing"),
            ("formula:widget", "Failed"), ("formula:later", "Skipped")])
        self.assertEqual(events[-1]["detail"], "Batch stopped before this item.")
        self.assertEqual(calls, ["widget", "widget"])
        self.assertEqual([row["status"] for row in result], ["Failed", "Skipped"])

    def test_window_rechecks_after_dry_run_and_verifies_outcome(self):
        rows = desk.window_request({"action": "scan"}, lambda _: report())
        for responses, expected in [
            ([report(), "", report(version="3"), report(version="3")], "Skipped"),
            ([report(), "", report(), "", report()], "Unverified"),
            ([report(), "", report(), "", "{}"], "Unverified"),
        ]:
            replies = iter(responses)
            result = desk.window_request({"action": "install", "selection": rows}, lambda _: next(replies))["results"]
            self.assertEqual(result[0]["status"], expected)

    def test_download_snapshot_filters_files(self):
        raw = (b"p12\0\nf4\0aw\0tREG\0s700\0i42\0n/a.incomplete\0\n"
               b"f5\0ar\0tREG\0s200\0i43\0n/b.incomplete\0\n"
               b"f6\0au\0tREG\0s500\0i44\0n/c.zip\0\n")
        with patch("subprocess.check_output", return_value=raw) as probe:
            self.assertEqual(desk.download_sizes(12), {b"42": 700})
            self.assertIn("-g", probe.call_args.args[0])
        with patch("subprocess.check_output", side_effect=OSError):
            self.assertIsNone(desk.download_sizes(12))

    @unittest.skipUnless(sys.platform == "darwin", "macOS lsof")
    def test_measure_local_download(self):
        code = """
import tempfile, time
with tempfile.NamedTemporaryFile(suffix='.incomplete') as f:
    for i in range(32):
        f.write(b'x' * 10000)
        f.flush()
        time.sleep(.1)
"""
        desk.execute([sys.executable, "-I", "-c", code], {}, 10, "formula:widget")
        events = [json.loads(line) for line in self.output.getvalue().splitlines()]
        self.assertTrue(any(e["stage"] == "Downloading" and e.get("rate", 0) > 0 for e in events))
        self.assertNotIn(".incomplete", self.output.getvalue())

    def test_invalid_diagnostic_bytes_do_not_fail_an_upgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            stub = Path(folder) / "stub"
            stub.write_text("#!/bin/sh\nprintf '\\377' >&2\nexit \"$2\"\n")
            stub.chmod(0o700)
            for key in (None, "formula:widget"):
                desk.execute([str(stub), "upgrade", "0"], {}, 5, key)
                with self.assertRaisesRegex(desk.UpgradeFailure, "exit 1"):
                    desk.execute([str(stub), "upgrade", "1"], {}, 5, key)

    def test_unusual_versions_only_hold_the_affected_item(self):
        for version in ["1.0—beta", "1" * 201, "1\u202e2"]:
            data = json.loads(report("odd", version=version))
            data["formulae"].append(json.loads(report())["formulae"][0])
            updates = desk.scan(lambda _: json.dumps(data))
            self.assertFalse(updates["formula:widget"].held)
            self.assertTrue(updates["formula:odd"].held)
            self.assertNotIn(version, updates["formula:odd"].label())
            self.assertIn("version", updates["formula:odd"].reason)
        for bad in [None, 123, "", "2\n", "2\x1b"]:
            with self.assertRaises(desk.Stop):
                desk.scan(lambda _: report(version=bad))

    def test_window_requires_explicit_opt_in_for_greedy_casks(self):
        for include in (False, True):
            calls = []
            data = json.loads(report("app"))
            data["casks"], data["formulae"] = data["formulae"], []

            def run(args):
                calls.append(args)
                return json.dumps(data)

            options = {"includeSelfUpdating": True} if include else {}
            rows = desk.window_request(dict(action="scan", **options), run)
            desk.window_request(dict(action="install", selection=rows, **options), run)
            self.assertEqual(len(calls), 6)
            for args in calls:
                self.assertEqual("--greedy" in args, include, args)
        with self.assertRaises(desk.Stop):
            desk.window_request(dict(action="scan", includeSelfUpdating="false"), run)

    def test_mixed_queue_limits_greedy_to_casks_and_full_scans(self):
        data = json.loads(report())
        data["casks"] = [dict(name="editor", installed_versions=["1"], current_version="2", pinned=False)]
        calls = []

        def run(args):
            calls.append(args)
            if args[0] == "outdated":
                if "--formula" in args:
                    return report()
                if "--cask" in args:
                    return json.dumps(dict(formulae=[], casks=data["casks"]))
                return json.dumps(data)
            if "--dry-run" not in args:
                data["formulae" if "--formula" in args else "casks"] = []

        rows = desk.window_request(dict(action="scan", includeSelfUpdating=True), run)
        batch = desk.window_request(dict(action="install", includeSelfUpdating=True, selection=rows), run)
        self.assertEqual([result["status"] for result in batch["results"]], ["Updated", "Updated"])
        self.assertIn(["outdated", "--json=v2", "--formula", "--", "widget"], calls)
        self.assertIn(["outdated", "--json=v2", "--greedy", "--cask", "--", "editor"], calls)
        for args in calls:
            self.assertEqual("--greedy" in args, "--formula" not in args, args)

    def test_common_cask_errors_are_actionable(self):
        self.assertIn("checksum", desk.upgrade_reason("Cask 'test' does not have a sha256 checksum defined.", 1))
        self.assertIn("interactive", desk.upgrade_reason("sudo: a terminal is required", 1))

    def test_inventory_still_requires_utf8(self):
        with tempfile.TemporaryDirectory() as folder:
            stub = Path(folder) / "stub"
            stub.write_text("#!/bin/sh\nprintf '\\377'\n")
            stub.chmod(0o700)
            with self.assertRaises(UnicodeDecodeError):
                desk.execute([str(stub), "outdated"], {}, 5)

    def test_sigterm_stops_active_child_before_next_upgrade(self):
        script = """
import json, runpy, signal, sys
from pathlib import Path
d = runpy.run_path(sys.argv[1])
signal.signal(signal.SIGTERM, d['interrupt'])
rows = [dict(name=n, installed_versions=['1'], current_version='2', pinned=False)
        for n in ['first', 'second']]
def run(args):
    if args[0] == 'outdated':
        return json.dumps(dict(formulae=rows, casks=[]))
    if '--dry-run' not in args:
        if args[-1] == 'second':
            Path('second').touch()
        d['execute']([sys.executable, '-I', '-c', sys.argv[2], str(Path.cwd())], {}, 12)
selection = d['window_request'](dict(action='scan'), run)
try:
    d['window_request'](dict(action='install', selection=selection), run)
except KeyboardInterrupt:
    print('stopped', flush=True)
"""
        child = """
import os, signal, sys, time
from pathlib import Path
root = Path(sys.argv[1])
def stop(*_):
    (root / 'terminated').touch()
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
(root / 'ready').touch()
time.sleep(10)
"""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with subprocess.Popen([sys.executable, "-I", "-B", "-c", script,
                                   str(Path(desk.__file__).resolve()), child],
                                  cwd=root, stdout=subprocess.PIPE, text=True) as proc:
                try:
                    deadline = time.monotonic() + 6
                    while not (root / "ready").exists() and time.monotonic() < deadline:
                        if proc.poll() is not None:
                            break
                        time.sleep(.03)
                    self.assertTrue((root / "ready").exists())
                    proc.terminate()
                    out, _ = proc.communicate(timeout=9)
                    self.assertEqual(proc.returncode, 0)
                    self.assertIn("stopped", out)
                    self.assertTrue((root / "terminated").exists())
                    self.assertFalse((root / "second").exists())
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_window_rejects_extra_fields_before_any_command(self):
        for action in ("scan", "install"):
            request = {"action": action, "extra": True}
            if action == "install":
                request["selection"] = [{}]
            with self.subTest(action=action), self.assertRaisesRegex(desk.Stop, "Unknown window request"):
                desk.window_request(request, lambda _: self.fail("Unexpected Homebrew invocation"))

    def window_error(self, *, missing_support=False):
        # Isolated Python obtains the home from the account record, not HOME.
        with tempfile.TemporaryDirectory() as tmp:
            support = Path(tmp) / "Library/Application Support"
            if not missing_support:
                support.mkdir(parents=True, mode=0o700)
            script = """
import os, pwd, runpy, sys
from types import SimpleNamespace
pwd.getpwuid = lambda uid: SimpleNamespace(pw_dir=os.getcwd(), pw_name='tester')
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
            result = subprocess.run([sys.executable, "-I", "-B", "-c", script, desk.__file__, "--window"],
                                    cwd=tmp, env={"HOME": tmp, "PATH": "/usr/bin:/bin"},
                                    input='{"action":"private-value"}', capture_output=True,
                                    text=True, timeout=5)
            if not missing_support:
                self.assertTrue((support / "Update Desk").is_dir())
            return result

    def test_missing_state_parent_returns_controlled_error(self):
        result = self.window_error(missing_support=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr, "")
        self.assertIn("Application Support", json.loads(result.stdout)["error"])

    def test_account_lookup_failure_returns_controlled_error(self):
        with patch("desk.pwd.getpwuid", side_effect=KeyError(501)), self.assertRaises(desk.Stop):
            desk.state_directory()

    def test_window_error_is_structured_and_omits_user_data(self):
        result = self.window_error()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout), {"error": "Unknown window request."})
        self.assertNotIn("private-value", result.stdout + result.stderr)

    def test_dependency_disappears_during_parent_upgrade(self):
        data = json.loads(report("parent"))
        data["formulae"].extend(json.loads(report("dependency"))["formulae"])
        upgraded = []

        def run(args):
            if args[0] == "outdated":
                return json.dumps(data)
            if "--dry-run" in args and args[-1] == "dependency":
                raise desk.UpgradeFailure("Already current.")
            if "--dry-run" not in args:
                upgraded.append(args[-1])
                data["formulae"] = []

        rows = desk.window_request({"action": "scan"}, run)
        results = desk.window_request({"action": "install", "selection": rows}, run)["results"]
        self.assertEqual(upgraded, ["parent"])
        self.assertEqual(results[1]["status"], "Skipped")
        self.assertIn("dependency", results[1]["detail"])

    def test_upgrade_does_not_wait_for_detached_diagnostic_writer(self):
        with tempfile.TemporaryDirectory() as folder:
            stub = Path(folder) / "stub"
            stub.write_text("""#!/usr/bin/python3 -I
import os, sys, time
if os.fork() == 0:
    os.setsid()
    time.sleep(4)
    os._exit(0)
sys.stderr.write('checksum mismatch' + 'x' * 300000 + 'permission denied')
sys.exit(int(sys.argv[2]))
""")
            stub.chmod(0o700)
            desk.execute([str(stub), "upgrade", "0"], {}, 2, "cask:demo")
            with self.assertRaisesRegex(desk.UpgradeFailure, "could not access"):
                desk.execute([str(stub), "upgrade", "1"], {}, 2)

    def test_failed_sample_keeps_download_state_without_stale_rate(self):
        samples = [{b"42": 5}, {b"42": 10}, None, {}]
        proc = SimpleNamespace(pid=123, stderr=None, returncode=0)
        proc.poll = lambda: None if samples else 0
        with patch("desk.time.monotonic", side_effect=range(12)), \
                patch("desk.download_sizes", side_effect=lambda _: samples.pop(0)):
            desk.monitor(proc, 20, "formula:widget")
        events = [json.loads(line) for line in self.output.getvalue().splitlines()]
        self.assertEqual([e["stage"] for e in events], ["Downloading"] * 3 + ["Installing"])
        self.assertIn("rate", events[1])
        self.assertNotIn("rate", events[2])

    def test_recovery_messages_omit_private_diagnostics(self):
        for diagnostic, hint in [
            ("App is currently running", "close"),
            ("It seems there is already an App at", "existing"),
            ("No space left on device", "disk space"),
            ("Could not resolve host", "network"),
            ("SSL certificate problem", "certificate"),
            ("You have not agreed to the Xcode license agreements", "license"),
        ]:
            with self.subTest(diagnostic=diagnostic):
                message = desk.upgrade_reason("Failed to download /private/user " + diagnostic, 1)
                self.assertIn(hint, message.lower())
                self.assertNotIn("/private/user", message)

    def test_interrupt_reports_active_item_and_retains_prior_failure(self):
        data = json.loads(report("first"))
        data["formulae"].extend(json.loads(report("second"))["formulae"])

        def run(args):
            if args[0] == "outdated":
                return json.dumps(data)
            if "--dry-run" in args:
                return
            if args[-1] == "first":
                raise desk.UpgradeFailure("Download failed.")
            raise KeyboardInterrupt

        rows = desk.window_request({"action": "scan"}, run)
        with self.assertRaises(KeyboardInterrupt):
            desk.window_request({"action": "install", "selection": rows}, run)
        events = [json.loads(line) for line in self.output.getvalue().splitlines()]
        self.assertEqual(events[-1]["stage"], "Interrupted")
        self.assertEqual(events[2]["detail"], "Download failed.")

    def test_terminal_report_and_picker_explain_held_items(self):
        def run(args):
            self.assertEqual(args[0], "outdated")
            return report(pinned=True)

        summary = desk.main([], run)
        desk.main(["--pick"], run, lambda _: self.fail("Nothing selectable"))
        for text in [summary, self.output.getvalue()]:
            self.assertIn("[review only]", text)
            self.assertIn("Homebrew has pinned this version", text)

    def test_fatal_stop_never_runs_another_command(self):
        data = json.loads(report("one"))
        data["formulae"].extend(json.loads(report(n))["formulae"][0] for n in ("two", "three"))
        stopped = False

        def run(args):
            nonlocal stopped
            self.assertFalse(stopped, "Unexpected command after timeout")
            if args[0] == "outdated":
                return json.dumps(data)
            if args[-1] == "two" and "--dry-run" not in args:
                stopped = True
                raise desk.Stop("Upgrade timed out.")

        rows = desk.window_request(dict(action="scan"), run)
        batch = desk.window_request(dict(action="install", selection=rows), run)
        self.assertIsNone(batch["inventory"])
        self.assertIn("timed out", batch["error"])
        self.assertEqual([r["status"] for r in batch["results"]], ["Unverified", "Failed", "Skipped"])

    def test_batch_refresh_reuses_final_report_and_targets_rechecks(self):
        calls = []
        def run(args):
            calls.append(args)
            if args[0] == "outdated":
                return report("later") if len(calls) == 5 else report()
        rows = desk.window_request(dict(action="scan"), lambda _: report())
        batch = desk.window_request(dict(action="install", selection=rows), run)
        self.assertEqual(calls[2], ["outdated", "--json=v2", "--formula", "--", "widget"])
        self.assertEqual(batch["inventory"][0]["key"], "formula:later")
        self.assertEqual(batch["results"][0]["status"], "Updated")
        self.assertEqual(len(calls), 5)

    def test_missing_cask_pin_uses_verified_fallback(self):
        data = dict(formulae=[], casks=[dict(name=n, installed_versions=["1"], current_version="2")
                                      for n in ("app", "fixed")])
        def run(args):
            if args[0] == "outdated":
                return json.dumps(data)
            if args == ["--version"]:
                return "Homebrew 7.0.21-202-g69cd2e8\n"
            self.assertEqual(args, ["list", "--cask", "--pinned"])
            return "fixed\n"

        data["casks"].append(dict(name="explicit", installed_versions=["1"], current_version="2", pinned=True))
        rows = desk.scan(run)
        self.assertTrue(rows["cask:explicit"].held)
        self.assertFalse(rows["cask:app"].held)
        self.assertTrue(rows["cask:fixed"].held)
        legacy = desk.scan(lambda args: "Homebrew 4.6.0" if args == ["--version"] else json.dumps(data))
        self.assertTrue(legacy["cask:app"].held)
        self.assertIn("brew update", legacy["cask:app"].reason)

    def test_qualified_and_mixed_case_pins_keep_short_names_locked(self):
        data = json.loads(report())
        data["casks"] = [dict(name=name, installed_versions=["1"], current_version="2")
                         for name in ("editor", "viewer", "free", "Org/Tap/Other")]

        def run(args):
            if args[0] == "outdated":
                return json.dumps(data)
            if args == ["--version"]:
                return "Homebrew 7.0.21"
            self.assertEqual(args, ["list", "--cask", "--pinned"])
            return pins

        pins = "Org/Tap/Editor\nViewEr\n"
        rows = desk.scan(run)
        self.assertTrue(rows["cask:editor"].held)
        self.assertTrue(rows["cask:viewer"].held)
        self.assertTrue(rows["cask:Org/Tap/Other"].held)
        self.assertFalse(rows["cask:free"].held)
        self.assertFalse(rows["formula:widget"].held)
        for pins in ("Org/Bad", "--invalid", "Org/Tap/Bad Name", "org//oops"):
            with self.subTest(pins=pins), self.assertRaisesRegex(desk.Stop, "pinned apps"):
                desk.scan(run)

    def test_scan_interruption_never_warns_about_installers(self):
        def cancel(args):
            raise KeyboardInterrupt
        for args in ([], ["--pick"], ["--auto", "formula:widget"]):
            with self.assertRaisesRegex(desk.Stop, "Scan interrupted. Nothing updated"):
                desk.main(args, cancel)

    def test_rosetta_stops_before_checking_intel_homebrew(self):
        with patch("desk.os.uname", return_value=SimpleNamespace(machine="x86_64")), \
                patch("desk.subprocess.check_output", return_value="1\n"), \
                patch("desk.check_binary") as check, self.assertRaisesRegex(desk.Stop, "Rosetta"):
            desk.preflight()
        check.assert_not_called()

    def test_app_management_message_is_sanitized(self):
        message = desk.upgrade_reason("Operation not permitted: /private/data", 1)
        self.assertIn("App Management", message)
        self.assertNotIn("private", message)
