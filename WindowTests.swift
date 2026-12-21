import Foundation
import Combine

// Exercise the real Swift controller and its pipes without opening a window or invoking brew.
@main
struct WindowTests {
    @MainActor static func main() async throws {
        let script = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer {
            try? FileManager.default.removeItem(at: script)
            try? FileManager.default.removeItem(at: script.appendingPathExtension("refresh"))
        }
        try #"""
        import json, pathlib, sys, time
        request = json.load(sys.stdin)
        if request['action'] == 'install':
            pathlib.Path(__file__).with_suffix(".refresh").touch()
            if request['selection'][0]['key'] == 'formula:stale':
                print(json.dumps({'error': 'The selection changed. Check again and review the new versions.'}))
                sys.exit(1)
            if len(request['selection']) > 1:
                for item, stage in zip(request['selection'], ['Pending', 'Failed', 'Installing']):
                    detail = 'Download failed.' if stage == 'Failed' else ''
                    print(json.dumps(dict(key=item['key'], stage=stage, detail=detail)), flush=True)
                if request['includeSelfUpdating']:
                    if request['selection'][0]['key'] == 'formula:one':
                        sys.exit(23)
                    print(json.dumps(dict(results=[], inventory=[], error=None)), flush=True)
                    sys.exit(0)
                time.sleep(6)
                sys.exit(1)
            item, = request['selection']
            assert set(item) == {'key', 'installed', 'target', 'held', 'reason'}
            if request['includeSelfUpdating']:
                message = 'Homebrew upgrade timed out. Check active installers before retrying.'
                print(json.dumps(dict(key=item['key'], stage='Failed', detail=message)), flush=True)
                result = dict(key=item['key'], status='Failed', detail=message)
                print(json.dumps(dict(results=[result], inventory=None, error=message)), flush=True)
            else:
                print(json.dumps(dict(key=item['key'], stage='Pending')), flush=True)
                print('Checking results…', flush=True)
                print(json.dumps(dict(key=item['key'], stage='Updated', detail='Done')), flush=True)
                result = dict(key=item['key'], status='Updated', detail='Done')
                print(json.dumps(dict(results=[result], inventory=[], error=None)), flush=True)
            print('warning after JSON', file=sys.stderr)
        elif request['includeSelfUpdating']:
            print(json.dumps({'error': 'Unknown window request.'}), flush=True)
            print('private diagnostic', file=sys.stderr)
            sys.exit(1)
        elif pathlib.Path(__file__).with_suffix(".refresh").exists():
            sys.exit(24)
        else:
            print(json.dumps([dict(key='cask:iterm2', installed='1', target='2', reason='', held=False)]), flush=True)
            print('warning after scan', file=sys.stderr)
        """#.write(to: script, atomically: true, encoding: .utf8)
        let desk = Desk(script: script)
        await desk.run()
        precondition(desk.rows.count == 1 && desk.rows[0].name == "iTerm" && desk.error.isEmpty)
        let item = desk.rows[0]
        let missing = Desk(script: nil)
        await missing.run([item])
        precondition(missing.stopTitle == "No updates started" && !missing.showingResults)
        precondition(missing.outcomes.isEmpty && missing.error == "The updater is missing. Rebuild Update Desk.")
        await missing.run()
        precondition(missing.error == "The updater is missing. Rebuild Update Desk.")
        let stale = Desk(script: script)
        let changed = Package(key: "formula:stale", installed: "1", target: "2", reason: "", held: false)
        stale.rows = [changed]
        stale.checked = Date()
        await stale.run([changed])
        precondition(stale.error == "The selection changed. Check again and review the new versions.")
        precondition(stale.rows.isEmpty && stale.checked == nil && stale.stopTitle == "No updates started")
        precondition(stale.outcomes.isEmpty && !stale.showingResults)
        var messages = [String]()
        let observer = desk.$activity.sink { messages.append($0) }
        await desk.run([item])
        observer.cancel()
        precondition(messages.contains("Checking results…") && !messages.contains("Preparing next update…"))
        precondition(!messages.contains("Refreshing update list…") && desk.checked != nil && desk.rows.isEmpty)
        let timeout = Desk(script: script)
        timeout.includeSelfUpdating = true
        await timeout.run([item])
        precondition(timeout.error == "Homebrew upgrade timed out. Check active installers before retrying.")
        precondition(timeout.checked == nil)
        precondition(timeout.showingResults && timeout.outcomes.first?.status == "Failed")
        let previousFailure = timeout.error
        timeout.showingResults = false
        timeout.includeSelfUpdating = false
        // Allow a deliberate scan after the fixture rejected any automatic refresh.
        try FileManager.default.removeItem(at: script.appendingPathExtension("refresh"))
        await timeout.run()
        precondition(timeout.error.isEmpty && timeout.batchError == previousFailure)
        precondition(desk.showingResults && desk.summary == "1 updated" && !desk.error.contains("partial"))
        precondition(!desk.busy && !Lifecycle.busy && desk.running == nil)
        desk.includeSelfUpdating = true
        await desk.run()
        precondition(desk.error == "Unknown window request.")
        precondition(desk.batchError.isEmpty && desk.summary == "1 updated")
        let queue = Desk(script: script)
        let items = ["one", "two", "three", "four"].map {
            Package(key: "formula:" + $0, installed: "1", target: "2", reason: "", held: false)
        }
        let install = Task { await queue.run(items) }
        for _ in 0..<250 {
            if queue.events[items[2].key]?.stage == "Installing" { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        precondition(queue.stopButtonTitle == "Stop queue")
        queue.stop()
        await install.value
        precondition(queue.stopTitle == "Queue stopped" && queue.showingResults)
        precondition(queue.outcomes.map(\.status) == ["Unverified", "Failed", "Interrupted", "Skipped"])
        precondition(queue.outcomes[1].detail == "Download failed.")
        precondition(queue.summary.contains("1 interrupted"))
        let crash = Desk(script: script)
        crash.includeSelfUpdating = true
        var refreshed = false
        let watch = crash.$activity.sink { if $0 == "Refreshing update list…" { refreshed = true } }
        await crash.run(items)
        watch.cancel()
        precondition(!refreshed && crash.showingResults && !crash.busy, "Recover without a new scan")
        precondition(crash.outcomes.map(\.status) == ["Unverified", "Failed", "Interrupted", "Skipped"])
        precondition(crash.outcomes[1].detail == "Download failed.")
        precondition(crash.error.contains("active installers") && crash.checked == nil && crash.rows.isEmpty)
        // Even valid JSON must account for all approved items.
        let incomplete = Desk(script: script)
        incomplete.includeSelfUpdating = true
        await incomplete.run(Array(items.reversed()))
        precondition(incomplete.showingResults && incomplete.error.contains("incomplete results"))
        precondition(incomplete.outcomes.map(\.key) == Array(items.reversed()).map(\.key))
        // A dependency can fail after an unpin but before any selected item starts.
        try #"""
        import json, sys
        json.load(sys.stdin)
        print(json.dumps(dict(stage="Resolving", detail="Updating deno")), flush=True)
        print(json.dumps(dict(key="formula:other", stage="Downloading", rate=30)))
        print(json.dumps(dict(key="formula:deno", stage="Downloading", rate=1542432)))
        print(json.dumps(dict(key="formula:deno", stage="Installing")))
        print(json.dumps(dict(error="Dependency update failed.")))
        sys.exit(1)
        """#.write(to: script, atomically: true, encoding: .utf8)
        let resolving = Desk(script: script)
        var dependencyProgress = [String]()
        let activityObserver = resolving.$activity.sink { dependencyProgress.append($0) }
        let dependency = Dependency(name: "deno", installed: "1", target: "2", affected: ["two"],
                                    requiredBy: ["formula:two"])
        await resolving.run(Array(items.prefix(2)), resolution: Resolution(choice: .relock, dependencies: [dependency]))
        activityObserver.cancel()
        precondition(dependencyProgress.contains("Updating deno"))
        precondition(dependencyProgress.contains { $0.hasPrefix("deno · Downloading") && $0.hasSuffix("/s") })
        precondition(dependencyProgress.contains("deno · Installing"))
        precondition(!dependencyProgress.contains { $0.contains("other") })
        precondition(resolving.stopTitle == "Queue stopped" && resolving.showingResults)
        precondition(resolving.outcomes.map(\.status) == ["Skipped", "Skipped"])
        precondition(resolving.batchError.contains("Dependency update failed."))
        // A stalled release check can be cancelled without disturbing the package selection.
        try #"import time; time.sleep(8)"#.write(to: script, atomically: true, encoding: .utf8)
        let updater = Desk(script: script, appScript: script)
        updater.rows = [item]
        updater.selected = [item.key]
        let lookup = Task { await updater.checkApp() }
        for _ in 0..<250 {
            if updater.running?.isRunning == true { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        precondition(updater.busy && updater.showAppUpdate && updater.checkingAppVersion)
        updater.stop()
        await lookup.value
        precondition(!updater.stopping && !updater.checkingAppVersion && !updater.showAppUpdate && updater.canCheckApp)
        precondition(updater.appError.isEmpty && updater.appReport == nil && updater.running == nil)
        precondition(updater.selected == [item.key])
        // The updater must show notes before it can submit the exact reviewed tag.
        try #"""
        import json, pathlib, sys, time
        if len(sys.argv) == 1:
            print(json.dumps(dict(current="0.2.4", release=dict(version="0.2.5", beta=True,
                  tagID="a"*40, commit="b"*40, notes="Test notes"))))
        elif sys.argv[1:] == ["a"*40]:
            for _ in range(500):
                if pathlib.Path(__file__).with_suffix(".allow").exists():
                    break
                time.sleep(0.02)
            else:
                sys.exit(3)
            print(json.dumps(dict(installed=True)))
        else:
            sys.exit(2)
        """#.write(to: script, atomically: true, encoding: .utf8)
        await updater.checkApp(install: true)
        precondition(!updater.showAppUpdate && !updater.busy)
        await updater.checkApp()
        precondition(updater.showAppUpdate && updater.appReport?.release?.notes == "Test notes")
        precondition(updater.appReport?.current == "0.2.4" && !updater.busy)
        let allow = script.appendingPathExtension("allow")
        defer { try? FileManager.default.removeItem(at: allow) }
        let update = Task { await updater.checkApp(install: true) }
        for _ in 0..<250 {
            if updater.running?.isRunning == true { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        precondition(updater.busy && !updater.checkingAppVersion)
        updater.stop()
        precondition(!updater.stopping)
        try Data().write(to: allow)
        await update.value
        precondition(updater.appReport?.installed == true && !updater.busy && !Lifecycle.busy)
        updater.dismissAppUpdate()
        precondition(updater.showAppUpdate)
        updater.restartFailed = true
        updater.dismissAppUpdate()
        precondition(updater.showAppUpdate)
        updater.rows = [item]
        updater.selected = [item.key]
        await updater.prepareReview()
        await updater.run()
        precondition(updater.error.isEmpty && updater.rows.count == 1 && updater.review.isEmpty)
        try #"print('{"current":"0.2.5","release":null}')"#.write(to: script, atomically: true, encoding: .utf8)
        await updater.checkApp()
        precondition(updater.appReport?.installed == true && !updater.canCheckApp)
        let reopened = Desk(appScript: script)
        await reopened.checkApp()
        precondition(reopened.appReport?.current == "0.2.5" && reopened.appReport?.release == nil)
        reopened.dismissAppUpdate()
        precondition(!reopened.showAppUpdate && reopened.canCheckApp)
        try #"import sys; print('{"error":"Signature failed."}'); sys.exit(1)"#.write(to: script, atomically: true, encoding: .utf8)
        await reopened.checkApp()
        precondition(reopened.appError == "Signature failed." && reopened.appReport == nil)
        try #"""
        import json, sys, time
        assert json.load(sys.stdin)["action"] == "review"
        time.sleep(8)
        """#.write(to: script, atomically: true, encoding: .utf8)
        let reviewing = Desk(script: script)
        reviewing.rows = [item]
        reviewing.selected = [item.key]
        let check = Task { await reviewing.prepareReview() }
        for _ in 0..<250 {
            if reviewing.running?.isRunning == true { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        precondition(reviewing.stopButtonTitle == "Cancel review")
        reviewing.stop()
        await check.value
        precondition(reviewing.error == "Review cancelled. Nothing installed." && !reviewing.busy)
        precondition(reviewing.review.isEmpty && reviewing.stopButtonTitle == "Stop scan")
        try #"""
        import json, sys
        req = json.load(sys.stdin)
        plan = [dict(name="deno", installed="1", target="2", affected=["one"], requiredBy=["formula:one"])]
        if req["action"] == "review":
            assert "resolution" not in req
            assert [item["key"] for item in req["selection"]] == ["formula:one"]
            print(json.dumps(plan))
        else:
            assert req["action"] == "install"
            assert req["resolution"] == dict(choice="relock", dependencies=plan)
            print(json.dumps(dict(stage="Resolving", detail="Updating deno")))
            print(json.dumps(dict(results=[dict(key="formula:one", status="Updated", detail="Done")],
                                  inventory=[], pinNotice="Re-locked deno")))
        """#.write(to: script, atomically: true, encoding: .utf8)
        let blocked = Desk(script: script)
        blocked.rows = [items[0], items[1]]
        blocked.selected = [items[0].key]
        // Filtering out a selected tool must not bypass its dependency check.
        blocked.search = "two"
        await blocked.prepareReview()
        precondition(blocked.dependencies.first?.name == "deno" && blocked.review.map(\.key) == ["formula:one"])
        precondition(blocked.queue.isEmpty && blocked.resolutionChoice == nil)
        await blocked.installReview()
        precondition(!blocked.review.isEmpty && blocked.outcomes.isEmpty)
        blocked.dismissReview()
        precondition(blocked.review.isEmpty && blocked.dependencies.isEmpty && blocked.selected.count == 1)
        await blocked.prepareReview()
        blocked.resolutionChoice = .relock
        await blocked.installReview()
        precondition(blocked.batchError.isEmpty)
        precondition(blocked.pinNotice == "Re-locked deno" && blocked.summary == "1 updated")
        precondition(blocked.dependencies.isEmpty && blocked.resolutionChoice == nil)
        print("Window tests passed")
    }
}
