"""Run the window protocol against a stateful, offline Homebrew fixture."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import desk


class Dependencies(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        output = contextlib.redirect_stdout(io.StringIO())
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)
        self.pins = {"deno", "node", "other"}
        self.retained = {}
        self.versions = dict.fromkeys(["node", "deno", "summarize", "yt-dlp", "free"], "1")
        self.uses = {"node": ["gemini-cli", "summarize"], "deno": ["summarize", "yt-dlp"]}
        self.changes = []
        self.selection = [r for r in desk.window_request(dict(action="scan"), self.brew) if not r["held"]]

    def brew(self, args):
        name = args[-1]
        if args[0] == "outdated":
            return json.dumps(dict(casks=[], formulae=[
                dict(name=k, installed_versions=self.retained.get(k, []) + [v], current_version="2", pinned=k in self.pins)
                for k, v in self.versions.items() if v != "2" and ("--" not in args or k == name)]))
        if args == ["list", "--formula", "--pinned"]:
            return "\n".join(sorted(self.pins))
        if args == ["uses", "--installed", "--recursive", "--", name]:
            return "\n".join(self.uses[name])
        if args == ["upgrade", "--dry-run", "--formula", "--", name]:
            blocked = [d for d, users in self.uses.items()
                       if name in users and d in self.pins and self.versions[d] != "2"]
            if blocked:
                message = (f"Error: You must `brew unpin {' '.join(blocked)}` as installing "
                           f"{name} requires the latest version of pinned dependencies.")
                raise desk.UpgradeFailure.from_output(message, 1, name)
            return ""
        if args == ["info", "--json=v2", "--formula", "--", name]:
            return json.dumps(dict(formulae=[dict(name=name, tap="homebrew/core",
                linked_keg=self.versions[name], installed=[dict(version=v)
                    for v in self.retained.get(name, []) + [self.versions[name]]])]))
        if args[0] in ("pin", "unpin", "upgrade"):
            self.assertEqual(args[1:], ["--formula", "--", name])
            self.changes.append((args[0], name))
            if args[0] == "pin":
                self.pins.add(name)
            elif args[0] == "unpin":
                self.pins.remove(name)
            else:
                self.assertNotIn(name, self.pins)
                self.versions[name] = "2"
            return ""
        self.fail(args)

    def review(self):
        return desk.window_request(dict(action="review", selection=self.selection), self.brew)

    def test_review_shows_shared_blocker_once_and_other_affected_tools(self):
        self.assertEqual(self.review(), [
            dict(name="deno", installed="1", target="2", affected=["summarize", "yt-dlp"],
                 requiredBy=["formula:summarize", "formula:yt-dlp"]),
            dict(name="node", installed="1", target="2", affected=["gemini-cli", "summarize"],
                 requiredBy=["formula:summarize"])])
        self.assertEqual(self.changes, [])

    def install(self, choice, plan=None, run=None):
        resolution = dict(choice=choice, dependencies=self.review() if plan is None else plan)
        return desk.window_request(dict(action="install", selection=self.selection, resolution=resolution),
                                   run or self.brew, state=self.state)

    def test_skip_only_updates_unblocked_selection(self):
        result = self.install("skip")
        self.assertEqual(self.changes, [("upgrade", "free")])
        self.assertEqual([r["status"] for r in result["results"]], ["Skipped", "Skipped", "Updated"])

    def test_relock_before_retry_and_update_shared_dependency_once(self):
        batch = self.install("relock")
        self.assertEqual(self.pins, {"node", "deno", "other"})
        self.assertTrue(all(r["status"] == "Updated" for r in batch["results"]))
        for name in ("deno", "node"):
            self.assertEqual(self.changes.count(("upgrade", name)), 1)
            self.assertLess(self.changes.index(("pin", name)), self.changes.index(("upgrade", "summarize")))
        self.assertIn("Re-locked", batch["pinNotice"])
        self.assertFalse(list(self.state.iterdir()))

    def test_keep_unlocked_only_for_approved_dependencies(self):
        batch = self.install("unlock")
        self.assertEqual(self.pins, {"other"})
        self.assertIn("unlocked", batch["pinNotice"])
        self.assertFalse(list(self.state.iterdir()))

    def test_dependency_work_is_queue_wide_when_first_selection_is_unrelated(self):
        self.selection.reverse()
        self.assertEqual(self.selection[0]["key"], "formula:free")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.install("relock")
        events = [json.loads(line) for line in output.getvalue().splitlines() if line.startswith("{")]
        resolving = [event for event in events if event.get("stage") == "Resolving"]
        self.assertEqual([event["detail"] for event in resolving],
                         ["Unlocking deno, node", "Updating deno", "Updating node", "Restoring and verifying pins"])
        self.assertTrue(all(event.get("key") is None for event in resolving))
        self.assertTrue(any(event.get("key") == "formula:free" and event["stage"] == "Updated"
                            for event in events))

    def test_reject_changed_affected_apps_forged_names_and_unknown_choice(self):
        reviewed = self.review()
        self.uses["node"].append("another")
        with self.assertRaisesRegex(desk.Stop, "changed"):
            self.install("unlock", reviewed)
        plan = self.review()
        plan[0]["name"] = "--all"
        with self.assertRaises(desk.Stop):
            self.install("relock", plan)
        with self.assertRaises(desk.Stop):
            self.install("bad")
        self.assertFalse(self.changes)

    def test_interrupt_and_failed_resolution_relock_even_for_keep_unlocked(self):
        for failure in (KeyboardInterrupt(), desk.UpgradeFailure("Failed")):
            def fail_upgrade(args):
                if args == ["upgrade", "--formula", "--", "deno"]:
                    raise failure
                return self.brew(args)
            with self.assertRaises(type(failure)):
                self.install("unlock", run=fail_upgrade)
            self.assertEqual(self.pins, {"deno", "node", "other"})
            self.assertFalse(list(self.state.iterdir()))

    def test_failed_repin_blocks_writes_then_next_scan_recovers(self):
        def fail_repin(args):
            if args == ["pin", "--formula", "--", "deno"]:
                raise desk.Stop("pin failed")
            return self.brew(args)
        with self.assertRaisesRegex(desk.Stop, "retry recovery"):
            self.install("relock", run=fail_repin)
        self.assertEqual(self.pins, {"node", "other"})
        with self.assertRaisesRegex(desk.Stop, "recover"):
            desk.window_request(dict(action="install", selection=self.selection), self.brew, state=self.state)
        desk.window_request(dict(action="scan"), self.brew, state=self.state)
        self.assertEqual(self.pins, {"node", "deno", "other"})
        self.assertFalse(list(self.state.iterdir()))
        self.assertNotIn(("upgrade", "free"), self.changes)

    def test_invalid_recovery_never_runs_commands(self):
        (self.state / "restore-pins.json").write_text('["--all"]')
        with self.assertRaises(desk.Stop):
            desk.window_request(dict(action="scan"), lambda _: self.fail("unexpected brew"), state=self.state)

    def test_review_and_relock_with_retained_kegs(self):
        self.retained["node"] = ["0.8", "0.9"]
        plan = self.review()
        self.assertEqual({p["name"]: p["installed"] for p in plan}, {"deno": "1", "node": "1"})
        result = self.install("relock", plan)
        self.assertEqual(self.versions["node"], "2")
        self.assertIn("node", self.pins)
        self.assertTrue(all(row["status"] == "Updated" for row in result["results"]))

    def test_unverified_retained_versions_cannot_unlock(self):
        self.selection = self.selection[:1]
        for older in ["HEAD-abc", "latest", "0, 1", "2"]:
            self.retained["node"] = [older]
            self.assertEqual(self.review(), [])
        self.assertFalse(self.changes)

    def test_link_change_after_unlock_stops_before_upgrading(self):
        self.selection = self.selection[1:2]
        self.retained["deno"] = ["0"]
        def switch(args):
            info = self.brew(args)
            if args[0] == "info" and args[-1] == "deno" and "deno" not in self.pins:
                return info.replace('"linked_keg": "1"', '"linked_keg": "0"')
            return info
        with self.assertRaisesRegex(desk.Stop, "version.*changed"):
            self.install("relock", run=switch)
        self.assertIn("deno", self.pins)
        self.assertFalse(any(action == "upgrade" for action, _ in self.changes))

    def test_previous_keg_retained_after_upgrade(self):
        def retained(args):
            if args[0] == "info" and self.versions[args[-1]] == "2":
                info = json.loads(self.brew(args))
                info["formulae"][0]["installed"].append({"version": "1"})
                return json.dumps(info)
            return self.brew(args)
        self.assertIn("Re-locked", self.install("relock", run=retained)["pinNotice"])

    def test_no_partial_plan_when_one_blocker_is_unverified(self):
        def custom_node(args):
            if args[0] == "info" and args[-1] == "node":
                return self.brew(args).replace("homebrew/core", "other/tap")
            return self.brew(args)
        req = dict(action="review", selection=self.selection[:1])
        self.assertEqual(desk.window_request(req, custom_node), [])
        self.assertFalse(self.changes)

    def test_unrelated_or_injected_diagnostics_do_not_authorize_any_changes(self):
        for message in ("Error: You must `brew unpin node` as installing other requires the latest version of pinned dependencies.",
                        "Warning: brew unpin node` as installing summarize requires the latest version of pinned dependencies.",
                        "Error: You must `brew unpin --all` as installing summarize requires the latest version of pinned dependencies."):
            def unsafe(args):
                if args[0] == "upgrade":
                    raise desk.UpgradeFailure.from_output(message, 1, args[-1])
                return self.brew(args)
            self.assertEqual(desk.window_request(dict(action="review", selection=self.selection), unsafe), [])
        self.assertFalse(self.changes)

    def test_failed_selected_upgrade_does_not_leave_pins_unlocked(self):
        def failed(args):
            if args == ["upgrade", "--formula", "--", "summarize"]:
                raise desk.UpgradeFailure("Download failed")
            return self.brew(args)
        batch = self.install("unlock", run=failed)
        self.assertEqual(batch["results"][0]["status"], "Failed")
        self.assertIn("Re-locked", batch["pinNotice"])
        self.assertEqual(self.pins, {"node", "deno", "other"})

    def test_concurrent_instances_cannot_recover_active_work(self):
        def concurrent(args):
            if args[0] == "unpin":
                with self.assertRaisesRegex(desk.Stop, "Another Update Desk"):
                    desk.window_request(dict(action="scan"), self.brew, state=self.state)
            return self.brew(args)
        self.install("relock", run=concurrent)

    def test_homebrew_can_update_both_tools_while_resolving_dependencies(self):
        def automatic(args):
            result = self.brew(args)
            if args == ["upgrade", "--formula", "--", "deno"]:
                self.versions["yt-dlp"] = "2"
            if args == ["upgrade", "--formula", "--", "node"]:
                self.versions["summarize"] = "2"
            return result
        batch = self.install("unlock", run=automatic)
        for item in batch["results"][:2]:
            self.assertEqual(item["status"], "Updated")
            self.assertIn("dependency", item["detail"])
            self.assertNotIn(("upgrade", item["key"].split(":")[1]), self.changes)
        self.assertEqual(self.pins, {"other"})

    def test_keg_only_tool_updated_alongside_its_dependency(self):
        self.selection = [row for row in self.selection if row["key"] == "formula:yt-dlp"]

        def automatic(args):
            result = self.brew(args)
            if args == ["upgrade", "--formula", "--", "deno"]:
                self.versions["yt-dlp"] = "2"
            if args[0] == "info" and args[-1] == "yt-dlp":
                info = json.loads(result)
                info["formulae"][0].update(keg_only=True, linked_keg=None,
                                            installed=[{"version": "1"}, {"version": "2"}])
                return json.dumps(info)
            return result

        batch = self.install("unlock", run=automatic)
        self.assertEqual(batch["results"][0]["status"], "Updated")
        self.assertNotIn(("upgrade", "yt-dlp"), self.changes)
        self.assertEqual(self.pins, {"node", "other"})

    def test_unlinked_keg_cannot_authorize_pin_changes_or_unconfirmed_updates(self):
        formula = dict(name="tool", tap="homebrew/core", installed=[{"version": "2"}],
                       linked_keg=None, keg_only=True)
        def info(args):
            return json.dumps(dict(formulae=[dict(formula, **change)]))

        change = {}
        self.assertIsNone(desk.installed_version(info, "tool"))
        for change in (dict(name="different"), dict(tap="other/tap"), dict(keg_only=False),
                       dict(keg_only="true"), dict(installed=[{"version": "1"}]),
                       dict(linked_keg="1", installed=[{"version": "1"}, {"version": "2"}])):
            with self.subTest(change=change):
                self.assertNotEqual(desk.installed_version(info, "tool", keg_only_target="2"), "2")

    def test_disappeared_tool_with_unexpected_version_is_not_a_success(self):
        def unverified(args):
            result = self.brew(args)
            if args == ["upgrade", "--formula", "--", "deno"]:
                self.versions["yt-dlp"] = "2"
            if args[0] == "info" and args[-1] == "yt-dlp":
                return result.replace('"2"', '"3"')
            return result
        batch = self.install("unlock", run=unverified)
        self.assertEqual(batch["results"][1]["status"], "Unverified")
        self.assertEqual(self.pins, {"deno", "node", "other"})
