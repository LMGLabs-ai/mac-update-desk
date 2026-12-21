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
        precondition(desk.showingResults && desk.summary == "1 updated" && !desk.error.contains("partial"))
        precondition(!desk.busy && !Lifecycle.busy && desk.running == nil)
        desk.includeSelfUpdating = true
        await desk.run()
        precondition(desk.error == "Unknown window request.")
        let queue = Desk(script: script)
        let items = ["one", "two", "three", "four"].map {
            Package(key: "formula:" + $0, installed: "1", target: "2", reason: "", held: false)
        }
        let install = Task { await queue.run(items) }
        for _ in 0..<250 {
            if queue.events[items[2].key]?.stage == "Installing" { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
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
        // The updater must show notes before it can submit the exact reviewed tag.
        try #"""
        import json, sys
        if len(sys.argv) == 1:
            print(json.dumps(dict(current="0.2.4", release=dict(version="0.2.5", beta=True,
                  tagID="a"*40, commit="b"*40, notes="Test notes"))))
        elif sys.argv[1:] == ["a"*40]:
            print(json.dumps(dict(installed=True)))
        else:
            sys.exit(2)
        """#.write(to: script, atomically: true, encoding: .utf8)
        let updater = Desk(appScript: script)
        await updater.checkApp(install: true)
        precondition(!updater.showAppUpdate && !updater.busy)
        await updater.checkApp()
        precondition(updater.showAppUpdate && updater.appReport?.release?.notes == "Test notes")
        precondition(updater.appReport?.current == "0.2.4" && !updater.busy)
        await updater.checkApp(install: true)
        precondition(updater.appReport?.installed == true && !updater.busy && !Lifecycle.busy)
        try #"print('{"current":"0.2.5","release":null}')"#.write(to: script, atomically: true, encoding: .utf8)
        await updater.checkApp()
        precondition(updater.appReport?.current == "0.2.5" && updater.appReport?.release == nil)
        try #"import sys; print('{"error":"Signature failed."}'); sys.exit(1)"#.write(to: script, atomically: true, encoding: .utf8)
        await updater.checkApp()
        precondition(updater.appError == "Signature failed." && updater.appReport == nil)
        print("Window tests passed")
    }
}
