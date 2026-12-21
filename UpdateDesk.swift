import SwiftUI
import AppKit

struct Package: Codable, Identifiable {
    let key, installed, target, reason: String
    let held: Bool
    var id: String { key }
    var app: Bool { key.hasPrefix("cask:") }
    var token: String { String(key.drop(while: { $0 != ":" }).dropFirst()) }
    var name: String { Self.displayName(key) }

    static func displayName(_ key: String) -> String {
        let token = String(key.drop(while: { $0 != ":" }).dropFirst())
        let app = key.hasPrefix("cask:")
        let names = ["visual-studio-code": "Visual Studio Code", "vlc": "VLC", "iterm2": "iTerm",
                     "1password-cli": "1Password CLI", "gcloud-cli": "Google Cloud CLI",
                     "git": "Git", "node": "Node.js", "ffmpeg": "FFmpeg"]
        return names[token] ?? (app ? token.replacingOccurrences(of: "-", with: " ").capitalized : token)
    }
    // Snapshot icons once per scan. They never go back to the helper.
    enum CodingKeys: String, CodingKey { case key, installed, target, reason, held }
    var icon: NSImage?

    @MainActor mutating func loadIcon() {
        guard app, !token.contains("/") else { return }
        let files = FileManager.default
        for folder in [files.homeDirectoryForCurrentUser.appendingPathComponent("Applications"),
                       URL(fileURLWithPath: "/Applications")] {
            let path = folder.appendingPathComponent("\(name).app").path
            if files.fileExists(atPath: path) {
                icon = NSWorkspace.shared.icon(forFile: path)
                return
            }
        }
    }
}

struct Outcome: Decodable, Identifiable {
    let key, status, detail: String
    var id: String { key }
}

struct BatchReport: Decodable {
    let results: [Outcome]
    let inventory: [Package]?
    let error: String?
}

struct AppReport: Decodable {
    struct Release: Decodable {
        let version, notes, tagID, commit: String
        let beta: Bool
    }
    let current: String?
    let release: Release?
    let installed: Bool?
}

struct UpdateEvent: Decodable {
    let key, stage: String
    let rate: Int64?
    let detail: String?
    var active: Bool { ["Checking", "Downloading", "Installing"].contains(stage) }
    var label: String {
        if stage == "Pending" { return "Awaiting verification" }
        if let rate {
            return "Downloading · " + ByteCountFormatter.string(fromByteCount: rate, countStyle: .decimal) + "/s"
        }
        return stage
    }
}

struct Request: Codable {
    let action: String
    let selection: [Package]?
    let includeSelfUpdating: Bool
}

@MainActor
final class Lifecycle: NSObject, NSApplicationDelegate {
    static var busy = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        // A helper that exits before reading its request must not kill the app.
        signal(SIGPIPE, SIG_IGN)
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if Self.busy {
            NSSound.beep()
            return .terminateCancel
        }
        return .terminateNow
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

// Keep SwiftUI's window delegate. Removing closable also disables Command-W.
struct WindowGuard: NSViewRepresentable {
    let busy: Bool

    final class Anchor: NSView {
        var busy = false { didSet { updateWindow() } }
        override func viewDidMoveToWindow() { updateWindow() }

        private func updateWindow() {
            guard let window, window.styleMask.contains(.closable) == busy else { return }
            if busy { window.styleMask.remove(.closable) }
            else { window.styleMask.insert(.closable) }
        }
    }

    func makeNSView(context: Context) -> Anchor { Anchor() }
    func updateNSView(_ view: Anchor, context: Context) { view.busy = busy }
}

@MainActor
final class Desk: ObservableObject {
    private let script: URL?

    private let appScript: URL?
    @Published var showAppUpdate = false
    @Published private(set) var appReport: AppReport?
    @Published private(set) var appError = ""
    @Published var restartFailed = false

    init(script: URL? = Bundle.main.url(forResource: "desk", withExtension: "py"),
         appScript: URL? = Bundle.main.url(forResource: "self_update", withExtension: "py")) {
        self.script = script
        self.appScript = appScript
    }

    var canCheckApp: Bool {
        !busy && !showAppUpdate && review.isEmpty && !showingResults && explanation == nil
    }

    func checkApp(install: Bool = false) async {
        guard !busy, !Lifecycle.busy else { return }
        let tag = appReport?.release?.tagID
        if install && (!showAppUpdate || tag == nil) { return }
        Lifecycle.busy = true
        activity = install ? "Verifying and building Update Desk…" : "Checking for Update Desk releases…"
        appError = ""
        restartFailed = false
        appReport = nil
        showAppUpdate = true
        defer {
            Lifecycle.busy = false
            activity = ""
        }
        do {
            let args = install ? [tag].compactMap { $0 } : []
            let output = try await invoke(appArguments: args)
            let report = try JSONDecoder().decode(AppReport.self, from: Data(output.utf8))
            guard install ? report.installed == true : report.current != nil else {
                throw Failure(message: "Couldn’t confirm the Update Desk version.")
            }
            appReport = report
        } catch {
            appError = (error as? HelperError)?.error ?? (error as? Failure)?.message
                ?? "Couldn’t verify Update Desk. Check your connection and try again."
        }
    }

    @Published var search = ""
    @Published var includeSelfUpdating = false
    @Published private(set) var stopping = false
    @Published private(set) var stopTitle = ""
    @Published private(set) var running: Process?
    @Published var confirmStop = false

    func stop() {
        guard let running, running.isRunning, !stopping else { return }
        stopping = true
        activity = "Stopping… Keep this window open."
        running.terminate()
    }

    private func recoveryResult(for item: Package) -> Outcome {
        guard let event = events[item.key] else {
            return Outcome(key: item.key, status: "Skipped", detail: "Queue stopped before this item.")
        }
        if event.stage == "Pending" {
            return Outcome(key: item.key, status: "Unverified", detail: "Upgrade finished. Scan again to verify.")
        }
        if event.active {
            return Outcome(key: item.key, status: "Interrupted", detail: "Stopped during this item. Check Homebrew before retrying.")
        }
        return Outcome(key: item.key, status: event.stage, detail: event.detail ?? "")
    }

    private func stopped() {
        if !queue.isEmpty { outcomes = queue.map(recoveryResult) }
        rows = []
        selected.removeAll()
        checked = nil
        stopTitle = queue.isEmpty ? "Scan stopped" : "Queue stopped"
        let message = queue.isEmpty ? "Choose Check again to retry." :
            "Some changes may be partial. Check active installers before scanning again."
        error = [error, message].filter { !$0.isEmpty }.joined(separator: " ")
    }

    @Published var review: [Package] = []
    @Published var explanation: Package?
    @Published var rows: [Package] = []
    @Published var selected = Set<String>()
    @Published var activity = ""
    @Published var error = ""
    @Published var outcomes: [Outcome] = []
    @Published var queue: [Package] = []
    @Published var events: [String: UpdateEvent] = [:]
    @Published var showingResults = false
    var summary: String {
        ["Updated", "Skipped", "Failed", "Interrupted", "Unverified"].compactMap { status in
            let count = outcomes.filter { $0.status == status }.count
            return count == 0 ? nil : "\(count) \(status.lowercased())"
        }.joined(separator: " · ")
    }
    @Published var checked: Date?
    var busy: Bool { !activity.isEmpty }
    var picks: [Package] { rows.filter { !$0.held && selected.contains($0.key) }.sorted { !$0.app && $1.app } }

    private func display(_ packages: [Package]) {
        var items = packages
        for index in items.indices { items[index].loadIcon() }
        rows = items
        checked = Date()
    }

    func run(_ approved: [Package]? = nil) async {
        guard !busy, !Lifecycle.busy else { return }
        let installing = approved != nil
        Lifecycle.busy = true
        defer {
            queue = []
            events = [:]
            Lifecycle.busy = false
            stopping = false
            confirmStop = false
            activity = ""
            if installing && !outcomes.isEmpty { showingResults = true }
        }
        error = ""
        stopTitle = ""
        selected.removeAll()
        if let approved {
            queue = approved
            showingResults = false
            outcomes = []
            activity = "Checking selected versions…"
            do {
                let report = try await invoke(Request(action: "install", selection: approved, includeSelfUpdating: includeSelfUpdating))
                let batch = try JSONDecoder().decode(BatchReport.self, from: Data(report.utf8))
                guard batch.results.map(\.key).sorted() == approved.map(\.key).sorted() else {
                    throw Failure(message: "The updater returned incomplete results.")
                }
                outcomes = batch.results
                if let inventory = batch.inventory, batch.error == nil {
                    display(inventory)
                } else {
                    rows = []
                    checked = nil
                    stopTitle = "Queue stopped"
                    error = batch.error ?? "Verification stopped. Check active installers before scanning again."
                }
            } catch let rejection as HelperError {
                rows = []
                checked = nil
                stopTitle = "No updates started"
                error = rejection.error
            } catch {
                if !stopping {
                    self.error = (error as? Failure)?.message ?? "Couldn’t confirm the update results."
                }
                // An installer may still be active if the helper exited unexpectedly.
                stopped()
            }
            return
        }
        activity = "Checking Homebrew…"
        do {
            let report = try await invoke(Request(action: "scan", selection: nil, includeSelfUpdating: includeSelfUpdating))
            display(try JSONDecoder().decode([Package].self, from: Data(report.utf8)))
        } catch {
            if stopping {
                stopped()
                return
            }
            rows = []
            checked = nil
            let message = (error as? HelperError)?.error ?? (error as? Failure)?.message
                ?? "Couldn’t read the Homebrew report."
            self.error = [self.error, message].filter { !$0.isEmpty }.joined(separator: " ")
        }
    }

    struct HelperError: Decodable, Error { let error: String }
    struct Failure: Error { let message: String }

    private func invoke(_ request: Request? = nil, appArguments: [String] = []) async throws -> String {
        guard let script = request == nil ? appScript : self.script else {
            throw HelperError(error: "The updater is missing. Rebuild Update Desk.")
        }
        let input = Pipe(), output = Pipe(), process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = ["-I", "-B", script.path] + (request == nil ? appArguments : ["--window"])
        process.currentDirectoryURL = URL(fileURLWithPath: "/")
        process.environment = ["PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "en_US.UTF-8"]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        let data = try request.map { try JSONEncoder().encode($0) } ?? Data()
        do { try process.run() } catch {
            throw HelperError(error: "Couldn’t start Python. Check Apple’s Command Line Tools.")
        }
        running = process
        defer {
            running = nil
            confirmStop = false
        }
        let writer = input.fileHandleForWriting
        let send = Task.detached {
            defer { try? writer.close() }
            try writer.write(contentsOf: data)
        }
        var verifying = false
        var last = ""
        var readFailure: Error?
        do {
            for try await line in output.fileHandleForReading.bytes.lines {
                last = line
                if request?.action == "install", line.hasPrefix("{"),
                   let event = try? JSONDecoder().decode(UpdateEvent.self, from: Data(line.utf8)),
                   let item = queue.first(where: { $0.key == event.key }) {
                    events[event.key] = event
                    if stopping || verifying { continue }
                    if event.active {
                        activity = "\(item.name) · \(event.label)"
                    } else {
                        activity = event.key == queue.last?.key ? "Finishing queue…" : "Preparing next update…"
                    }
                } else if !stopping && line == "Checking results…" {
                    verifying = true
                    activity = line
                }
            }
        } catch {
            if process.isRunning { process.terminate() }
            readFailure = error
        }
        let sent = await send.result
        await Task.detached { process.waitUntilExit() }.value
        if stopping { throw CancellationError() }
        guard process.terminationStatus == 0 else {
            let failure = try? JSONDecoder().decode(HelperError.self, from: Data(last.utf8))
            // Only a clean rejection before the first queue event rules out partial work.
            if request?.action == "install", events.isEmpty, readFailure == nil,
               process.terminationReason == .exit, process.terminationStatus == 1, let failure {
                throw failure
            }
            throw Failure(message: failure?.error ??
                "Couldn’t complete this request. Check Homebrew and Apple’s Command Line Tools before retrying.")
        }
        if let readFailure { throw readFailure }
        try sent.get()
        return last
    }
}

struct PackageLine: View {
    let package: Package
    var body: some View {
        HStack(spacing: 12) {
            if let icon = package.icon {
                Image(nsImage: icon).resizable().frame(width: 36, height: 36)
            } else {
                Image(systemName: package.app ? "app.dashed" : "terminal")
                    .font(.system(size: 19, weight: .medium))
                    .foregroundStyle(.white).frame(width: 33, height: 33)
                    .background((package.app ? Color.blue : Color.indigo).gradient, in: RoundedRectangle(cornerRadius: 8))
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(package.name).fontWeight(.semibold).textSelection(.enabled)
                Text(package.key).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            HStack(spacing: 9) {
                Text(package.installed).foregroundStyle(.secondary)
                Image(systemName: "arrow.right").foregroundStyle(.secondary).font(.caption)
                Text(package.target).fontWeight(.medium)
            }.monospacedDigit().accessibilityElement(children: .ignore)
                .accessibilityLabel("From \(package.installed) to \(package.target)")
        }.padding(.vertical, 7)
    }
}

struct UpdateQueue: View {
    @ObservedObject var desk: Desk

    var body: some View {
        let processed = desk.events.values.filter { !$0.active }.count
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("Update queue").font(.title.bold())
                Spacer()
                Text("\(processed) of \(desk.queue.count) processed").monospacedDigit()
            }
            ProgressView(value: Double(processed), total: Double(desk.queue.count))
            Text("Keep this window open or choose Stop queue. Speeds are estimates.")
                .font(.callout).foregroundStyle(.secondary)
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(desk.queue) { item in
                        let event = desk.events[item.key]
                        let active = event?.active == true
                        VStack(alignment: .leading, spacing: 2) {
                            PackageLine(package: item)
                            HStack(spacing: 7) {
                                if active {
                                    ProgressView().controlSize(.small)
                                } else {
                                    Image(systemName: symbol(event?.stage))
                                }
                                Text(event?.label ?? "Queued").monospacedDigit()
                            }.foregroundStyle(active ? Color.accentColor : .secondary)
                        }
                        .padding(.horizontal, 16).padding(.vertical, 10)
                        .background(active ? Color.accentColor.opacity(0.09) : .clear)
                        if item.key != desk.queue.last?.key { Divider() }
                    }
                }.background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
            }
        }.padding(24)
    }

    private func symbol(_ stage: String?) -> String {
        switch stage {
        case "Updated": return "checkmark.circle.fill"
        case "Failed", "Unverified": return "exclamationmark.triangle"
        case "Skipped": return "forward.end"
        case "Interrupted": return "stop.circle"
        case "Pending": return "clock"
        default: return "circle"
        }
    }
}

struct AppUpdateSheet: View {
    @ObservedObject var desk: Desk

    private func restart() {
        let config = NSWorkspace.OpenConfiguration()
        config.createsNewApplicationInstance = true
        NSWorkspace.shared.openApplication(at: Bundle.main.bundleURL, configuration: config) { app, _ in
            Task { @MainActor in
                if app != nil { NSApp.terminate(nil) }
                else { desk.restartFailed = true }
            }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack(spacing: 12) {
                Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 52, height: 52)
                VStack(alignment: .leading) {
                    Text("Update Desk").font(.title2.bold())
                    Text("App updates").foregroundStyle(.secondary)
                }
            }
            if desk.busy {
                ProgressView(desk.activity).controlSize(.small)
                Text("Keep this window open. Building a new version can take several minutes.")
                    .foregroundStyle(.secondary)
            } else if !desk.appError.isEmpty {
                Label(desk.appError, systemImage: "exclamationmark.triangle")
            } else if desk.appReport?.installed == true {
                Text(desk.restartFailed ? "Update installed. Quit and reopen Update Desk from ~/Applications." :
                        "Update installed. Restarting…")
            } else if let report = desk.appReport, let current = report.current {
                if let release = report.release {
                    Text("Version \(current) → \(release.version)\(release.beta ? " beta" : "")").font(.headline)
                    Label("Verified release signature", systemImage: "checkmark.seal").foregroundStyle(.green)
                    ScrollView {
                        Text(verbatim: release.notes).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                    }.frame(maxHeight: 140)
                    if let url = URL(string: "https://github.com/LMGLabs-ai/mac-update-desk/tree/" + release.commit) {
                        Link("Review source on GitHub", destination: url)
                    }
                    Text("Builds locally, saves the previous copy in ~/Applications, then restarts Update Desk. No Homebrew packages will be updated.")
                        .foregroundStyle(.secondary)
                } else {
                    Text("You’re up to date").font(.headline)
                    Text("Update Desk \(current) is installed.")
                }
            }
            if !desk.busy {
                HStack {
                    Spacer()
                    Button(desk.appReport?.release == nil ? "Done" : "Not now") {
                        desk.showAppUpdate = false
                    }.keyboardShortcut(.cancelAction)
                    if desk.appReport?.release != nil {
                        Button("Install and Restart") {
                            Task {
                                await desk.checkApp(install: true)
                                if desk.appReport?.installed == true { restart() }
                            }
                        }.buttonStyle(.borderedProminent)
                    }
                }.controlSize(.large)
            }
        }.padding(24).frame(width: 460).fixedSize(horizontal: false, vertical: true)
            .interactiveDismissDisabled(desk.busy)
    }
}

struct Dashboard: View {
    @ObservedObject var desk: Desk
    private var visible: [Package] {
        desk.rows.filter { desk.search.isEmpty || $0.name.localizedCaseInsensitiveContains(desk.search) ||
            $0.key.localizedCaseInsensitiveContains(desk.search) }
    }
    private var available: Int { desk.rows.filter { !$0.held }.count }
    private var headline: String {
        if !desk.stopTitle.isEmpty { return desk.stopTitle }
        if !desk.error.isEmpty && desk.checked == nil { return "Couldn’t refresh updates" }
        if desk.checked == nil { return "Checking for updates…" }
        if desk.rows.isEmpty { return "No updates in local Homebrew data" }
        if available == 0 { return "Only review items remain" }
        return "\(available) update\(available == 1 ? "" : "s") available"
    }

    @ViewBuilder
    func group(_ title: String, _ packages: [Package], apps: Bool = false) -> some View {
        if !packages.isEmpty {
            let ids = Set(packages.map(\.key))
            let all = ids.isSubset(of: desk.selected)
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text(title).font(.headline)
                    Spacer()
                    if apps && !desk.includeSelfUpdating {
                        Button(all ? (desk.search.isEmpty ? "Clear apps" : "Clear visible apps") : (desk.search.isEmpty ? "Select all apps" : "Select visible apps")) {
                            if all { desk.selected.subtract(ids) } else { desk.selected.formUnion(ids) }
                        }.buttonStyle(.link)
                    }
                }
                VStack(spacing: 0) {
                    ForEach(packages) { item in
                        if item.id != packages.first?.id { Divider() }
                        HStack(spacing: 12) {
                            if item.held {
                                Image(systemName: "lock").foregroundStyle(.secondary).frame(width: 16)
                            } else {
                                Toggle(item.name, isOn: Binding(get: { desk.selected.contains(item.id) }, set: {
                                    if $0 { desk.selected.insert(item.id) } else { desk.selected.remove(item.id) }
                                })).toggleStyle(.checkbox).labelsHidden().accessibilityLabel("Select \(item.name)")
                            }
                            PackageLine(package: item)
                            if item.held {
                                Button("Why?") { desk.explanation = item }.buttonStyle(.link)
                            }
                        }.padding(.horizontal, 14).padding(.vertical, 4)
                            .background(desk.selected.contains(item.id) ? Color.accentColor.opacity(0.08) : .clear)
                    }
                }.background(Color(nsColor: .controlBackgroundColor), in: RoundedRectangle(cornerRadius: 12))
                    .overlay(RoundedRectangle(cornerRadius: 12).stroke(.quaternary))
            }
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            if !desk.queue.isEmpty {
                UpdateQueue(desk: desk)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 20) {
                        VStack(alignment: .leading, spacing: 6) {
                            HStack {
                                Text(headline).font(.system(size: 27, weight: .bold))
                                Spacer()
                                Button("Check for Updates…") { Task { await desk.checkApp() } }
                                    .help("Check for a newer version of Update Desk")
                                    .disabled(!desk.canCheckApp)
                            }
                            if let date = desk.checked {
                                Text("Checked \(date.formatted(date: .omitted, time: .shortened)) · \(desk.rows.count - available) for review")
                                    .foregroundStyle(.secondary)
                            }
                            Text("Check again uses local Homebrew data. To refresh available versions, run brew update in Terminal first.")
                                .font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                            Toggle("Include apps that may update themselves", isOn: $desk.includeSelfUpdating)
                                .onChange(of: desk.includeSelfUpdating) { _ in
                                    Task { await desk.run() }
                                }
                            if desk.includeSelfUpdating {
                                Text("Select apps individually. Check the version in each app before replacing it.")
                                    .font(.callout).foregroundStyle(.secondary)
                            }
                            if !desk.outcomes.isEmpty {
                                Button("Last batch · " + desk.summary) { desk.showingResults = true }
                                    .buttonStyle(.link)
                            }
                            if !desk.error.isEmpty { Label(desk.error, systemImage: "exclamationmark.triangle").textSelection(.enabled) }
                        }
                        if visible.isEmpty && !desk.rows.isEmpty { Text("No matches. Try another name.").foregroundStyle(.secondary) }
                        group("Apps", visible.filter { $0.app && !$0.held }, apps: true)
                        group("Developer tools", visible.filter { !$0.app && !$0.held })
                        group("Needs review", visible.filter(\.held))
                        Label("Only software managed by Homebrew is shown.", systemImage: "info.circle")
                            .font(.callout).foregroundStyle(.secondary)
                    }.frame(maxWidth: .infinity, alignment: .leading).padding(25)
                }.disabled(desk.busy)
            }
            Divider()
            HStack {
                if desk.busy {
                    ProgressView().controlSize(.small)
                    Text(desk.activity).font(.callout).monospacedDigit().lineLimit(2)
                } else {
                    let eligible = Set(visible.filter { !$0.held && !($0.app && desk.includeSelfUpdating) }.map(\.key))
                    Button(desk.includeSelfUpdating ? (desk.search.isEmpty ? "Select all tools" : "Select visible tools") : (desk.search.isEmpty ? "Select All" : "Select Visible")) {
                        desk.selected.formUnion(eligible)
                    }.disabled(eligible.isSubset(of: desk.selected))
                    Text(desk.selected.isEmpty ? "No updates selected" : "\(desk.selected.count) selected").foregroundStyle(.secondary)
                    if !desk.selected.isEmpty { Button("Clear") { desk.selected.removeAll() }.buttonStyle(.link) }
                }
                Spacer()
                if desk.busy && !desk.showAppUpdate {
                    Button(desk.queue.isEmpty ? "Stop scan" : "Stop queue") {
                        if desk.queue.isEmpty { desk.stop() } else { desk.confirmStop = true }
                    }.disabled(desk.stopping || desk.running == nil)
                } else if !desk.busy {
                    Button("Review updates") { desk.review = desk.picks }.buttonStyle(.borderedProminent)
                        .controlSize(.large).disabled(desk.selected.isEmpty)
                }
            }.padding(16).background(.bar)
        }
        .frame(minWidth: 600, minHeight: 460)
        .toolbar {
            TextField("Search updates", text: $desk.search).textFieldStyle(.roundedBorder).frame(width: 165)
                .disabled(desk.busy)
            Button { Task { await desk.run() } } label: {
                Label("Check again", systemImage: "arrow.clockwise").labelStyle(.titleAndIcon)
            }.disabled(desk.busy).keyboardShortcut("r")
        }
        .task { if desk.checked == nil { await desk.run() } }
        .background(WindowGuard(busy: desk.busy))
        .alert("Stop the update queue?", isPresented: $desk.confirmStop) {
            Button("Keep going", role: .cancel) {}
            Button("Stop updates", role: .destructive) { desk.stop() }
        } message: {
            Text("This interrupts the current operation and skips the rest. Completed updates stay installed. Some installers may keep running or leave partial changes.")
        }
        .alert("Why is this locked?", isPresented: Binding(get: { desk.explanation != nil }, set: { if !$0 { desk.explanation = nil } })) {
            Button("OK") { desk.explanation = nil }
        } message: { Text(desk.explanation?.reason ?? "") }
        .sheet(isPresented: $desk.showAppUpdate) { AppUpdateSheet(desk: desk) }
        .sheet(isPresented: $desk.showingResults) {
            VStack(alignment: .leading, spacing: 14) {
                Text("Update results").font(.title2.bold())
                Text(desk.summary).font(.headline)
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        ForEach(desk.outcomes.sorted { ($0.status == "Updated" ? 1 : 0) < ($1.status == "Updated" ? 1 : 0) }) { result in
                            Divider()
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(Package.displayName(result.key)).fontWeight(.semibold)
                                    Text(result.key).font(.caption).foregroundStyle(.secondary)
                                }
                                Spacer()
                                Text(result.status).fontWeight(.medium)
                                    .foregroundStyle(result.status == "Updated" ? Color.green :
                                        (result.status == "Skipped" ? Color.secondary : Color.orange))
                            }
                            Text(result.detail).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        }
                    }.textSelection(.enabled)
                }.frame(height: min(300, CGFloat(desk.outcomes.count) * 85 + 20))
                if desk.outcomes.contains(where: { ["Failed", "Interrupted", "Unverified"].contains($0.status) }) {
                    Text("Some changes may be partial. Check Homebrew before retrying.").font(.callout)
                }
                HStack { Spacer(); Button("Done") { desk.showingResults = false }.keyboardShortcut(.defaultAction) }
            }.padding(24).frame(width: 510)
        }
        .sheet(isPresented: Binding(get: { !desk.review.isEmpty }, set: { if !$0 { desk.review = [] } })) {
            VStack(alignment: .leading, spacing: 16) {
                Text("Review \(desk.review.count) update\(desk.review.count == 1 ? "" : "s")").font(.title2.bold())
                Text("Save your work and close selected apps. Updates run individually. Blocked items are skipped. Homebrew may change related software and run installers.")
                ScrollView {
                    VStack { ForEach(desk.review) { item in PackageLine(package: item) } }
                }.frame(height: min(CGFloat(desk.review.count) * 64, 240))
                if desk.review.contains(where: \.app) {
                    Text("Some apps update themselves. Check the installed versions before replacing them.").foregroundStyle(.secondary)
                }
                HStack {
                    Spacer()
                    Button("Cancel") { desk.review = [] }.keyboardShortcut(.cancelAction)
                    Button("Install updates") {
                        let approved = desk.review
                        desk.review = []
                        Task { await desk.run(approved) }
                    }.buttonStyle(.borderedProminent)
                }.controlSize(.large)
            }.padding(24).frame(width: 510)
        }
    }
}

#if !WINDOW_TESTS
@main
struct UpdateDesk: App {
    @NSApplicationDelegateAdaptor(Lifecycle.self) var lifecycle
    @StateObject private var desk = Desk()
    var body: some Scene {
        Window("Update Desk", id: "desk") { Dashboard(desk: desk) }.defaultSize(width: 740, height: 720)
            .commands {
                CommandGroup(after: .appInfo) {
                    Button("Check for Updates…") { Task { await desk.checkApp() } }
                        .disabled(!desk.canCheckApp)
                }
            }
    }
}
#endif
