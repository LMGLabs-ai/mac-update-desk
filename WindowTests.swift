import Foundation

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
            item, = request['selection']
            assert set(item) == {'key', 'installed', 'target', 'held', 'reason'}
            print(json.dumps([dict(key=item['key'], status='Updated', detail='Done')]), flush=True)
            print('warning after JSON', file=sys.stderr)
        elif request['includeSelfUpdating']:
            print(json.dumps({'error': 'Unknown window request.'}), flush=True)
            print('private diagnostic', file=sys.stderr)
            sys.exit(1)
        elif pathlib.Path(__file__).with_suffix(".refresh").exists():
            time.sleep(6)
            print('[]')
        else:
            print(json.dumps([dict(key='cask:iterm2', installed='1', target='2', reason='', held=False)]), flush=True)
            print('warning after scan', file=sys.stderr)
        """#.write(to: script, atomically: true, encoding: .utf8)
        let desk = Desk(script: script)
        await desk.run()
        precondition(desk.rows.count == 1 && desk.rows[0].name == "iTerm" && desk.error.isEmpty)
        let item = desk.rows[0]
        let batch = Task { await desk.run([item]) }
        for _ in 0..<250 {
            if desk.activity == "Refreshing update list…", desk.running?.isRunning == true { break }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        let refreshing = desk.activity == "Refreshing update list…" && desk.queue.isEmpty
        desk.stop()
        await batch.value
        precondition(refreshing && desk.stopTitle == "Scan stopped", "Expected a separate refresh")
        precondition(desk.showingResults && desk.summary == "1 updated" && !desk.error.contains("partial"))
        precondition(!desk.busy && !Lifecycle.busy && desk.running == nil)
        desk.includeSelfUpdating = true
        await desk.run()
        precondition(desk.error == "Unknown window request.")
        print("Window tests passed")
    }
}
