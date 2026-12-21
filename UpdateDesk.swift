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
    let pinNotice: String?
}

struct Dependency: Codable, Identifiable {
    let name, installed, target: String
    let affected, requiredBy: [String]
    var id: String { name }
}

enum PinChoice: String, Codable {
    case relock, unlock, skip
}

struct Resolution: Codable {
    let choice: PinChoice
    let dependencies: [Dependency]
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
    let key: String?
    let stage: String
    let rate: Int64?
    let detail: String?
    var active: Bool { ["Checking", "Downloading", "Installing"].contains(stage) }
    var label: String {
        if stage == "Resolving" { return detail ?? "Resolving dependencies" }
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
    var resolution: Resolution? = nil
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
    @Published private(set) var showAppUpdate = false
    @Published private(set) var checkingAppVersion = false
    @Published private(set) var appReport: AppReport?
    @Published private(set) var appError = ""
    @Published var restartFailed = false

    init(script: URL? = Bundle.main.url(forResource: "desk", withExtension: "py"),
         appScript: URL? = Bundle.main.url(forResource: "self_update", withExtension: "py")) {
        self.script = script
        self.appScript = appScript
    }

    // After replacement this process would run the new bundle's helpers with the old UI.
    var needsRestart: Bool { appReport?.installed == true }
    private var canStart: Bool { !busy && !Lifecycle.busy && !needsRestart }

    var canCheckApp: Bool {
        canStart && !showAppUpdate && review.isEmpty && !showingResults && explanation == nil
    }

    func dismissAppUpdate() {
        guard !busy, !needsRestart else { return }
        showAppUpdate = false
    }

    func checkApp(install: Bool = false) async {
        guard canStart else { return }
        let tag = appReport?.release?.tagID
        if install && (!showAppUpdate || tag == nil) { return }
        Lifecycle.busy = true
        checkingAppVersion = !install
        activity = install ? "Verifying and building Update Desk…" : "Checking for Update Desk releases…"
        appError = ""
        restartFailed = false
        appReport = nil
        showAppUpdate = true
        defer {
            checkingAppVersion = false
            stopping = false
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
        } catch is CancellationError where !install {
            showAppUpdate = false
        } catch {
            appError = (error as? HelperError)?.error ?? (error as? Failure)?.message
                ?? "Couldn’t verify Update Desk. Check your connection and try again."
        }
    }

    @Published var search = ""
    @Published var showCheckInfo = false
    @Published var includeSelfUpdating = false
    @Published private(set) var stopping = false
    @Published private(set) var stopTitle = ""
    @Published private(set) var running: Process?
    @Published var confirmStop = false
    @Published private var reviewing = false

    var stopButtonTitle: String {
        if reviewing { return "Cancel review" }
        return queue.isEmpty ? "Stop scan" : "Stop queue"
    }

    func stop() {
        guard !showAppUpdate || checkingAppVersion else { return }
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
    @Published private(set) var dependencies: [Dependency] = []
    @Published var resolutionChoice: PinChoice?
    @Published private(set) var pinNotice = ""
    @Published private(set) var recoveryNotice = ""

    func prepareReview() async {
        guard canStart, review.isEmpty, !picks.isEmpty else { return }
        let selection = picks
        error = ""
        Lifecycle.busy = true
        reviewing = true
        activity = "Checking dependencies…"
        defer {
            reviewing = false
            activity = ""
            stopping = false
            Lifecycle.busy = false
        }
        do {
            let request = Request(action: "review", selection: selection, includeSelfUpdating: includeSelfUpdating)
            let output = try await invoke(request)
            dependencies = try JSONDecoder().decode([Dependency].self, from: Data(output.utf8))
            resolutionChoice = nil
            review = selection
        } catch {
            self.error = stopping ? "Review cancelled. Nothing installed." :
                (error as? Failure)?.message ?? (error as? HelperError)?.error ??
                "Couldn’t check dependencies. Check again before installing."
        }
    }

    func dismissReview() {
        review = []
        dependencies = []
        resolutionChoice = nil
    }

    func installReview() async {
        guard !review.isEmpty, dependencies.isEmpty || resolutionChoice != nil else { return }
        let selected = review
        let decision = resolutionChoice.map { Resolution(choice: $0, dependencies: dependencies) }
        dismissReview()
        await run(selected, resolution: decision)
    }
    @Published var explanation: Package?
    @Published var rows: [Package] = []
    @Published var selected = Set<String>()
    @Published var activity = ""
    @Published var error = ""
    @Published private(set) var batchError = ""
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

    func run(_ approved: [Package]? = nil, resolution: Resolution? = nil) async {
        guard canStart else { return }
        let installing = approved != nil
        Lifecycle.busy = true
        defer {
            queue = []
            events = [:]
            Lifecycle.busy = false
            stopping = false
            confirmStop = false
            activity = ""
            if installing && !outcomes.isEmpty {
                batchError = error
                showingResults = true
            }
        }
        error = ""
        stopTitle = ""
        recoveryNotice = ""
        selected.removeAll()
        if let approved {
            queue = approved
            showingResults = false
            outcomes = []
            batchError = ""
            pinNotice = ""
            activity = "Checking selected versions…"
            do {
                let report = try await invoke(Request(action: "install", selection: approved,
                    includeSelfUpdating: includeSelfUpdating, resolution: resolution))
                let batch = try JSONDecoder().decode(BatchReport.self, from: Data(report.utf8))
                guard batch.results.map(\.key).sorted() == approved.map(\.key).sorted() else {
                    throw Failure(message: "The updater returned incomplete results.")
                }
                outcomes = batch.results
                pinNotice = batch.pinNotice ?? ""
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
                if let resolution, resolution.choice != .skip {
                    self.error += " Choose Check again to recover any unfinished pin changes."
                }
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
        var beganResolution = false
        var last = ""
        var readFailure: Error?
        do {
            for try await line in output.fileHandleForReading.bytes.lines {
                last = line
                if request?.action == "scan", line.hasPrefix("{"),
                   let names = try? JSONDecoder().decode([String: [String]].self, from: Data(line.utf8))["recovered"] {
                    recoveryNotice = "Restored dependency pins — " + names.joined(separator: ", ")
                } else if request?.action == "install", line.hasPrefix("{"),
                   let event = try? JSONDecoder().decode(UpdateEvent.self, from: Data(line.utf8)) {
                    // Pins can change before any selected package has started.
                    if event.stage == "Resolving" {
                        beganResolution = true
                        if !stopping && !verifying { activity = event.label }
                        continue
                    }
                    guard let key = event.key else { continue }
                    guard let item = queue.first(where: { $0.key == key }) else {
                        // Shared dependency work must not advance a selected item's progress.
                        if beganResolution, events.isEmpty, !stopping, !verifying,
                           event.stage == "Downloading" || event.stage == "Installing",
                           let dependency = request?.resolution?.dependencies.first(where: { "formula:" + $0.name == key }) {
                            activity = "\(dependency.name) · \(event.label)"
                        }
                        continue
                    }
                    events[key] = event
                    if stopping || verifying { continue }
                    if event.active {
                        activity = "\(item.name) · \(event.label)"
                    } else {
                        activity = key == queue.last?.key ? "Finishing queue…" : "Preparing next update…"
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
            if request?.action == "install", !beganResolution, events.isEmpty, readFailure == nil,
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

// Keep glass on the controls. Lists need a stable reading surface as they scroll.
private struct DeskBackdrop: View {
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        Color(nsColor: .windowBackgroundColor)
            .overlay {
                if !reduceTransparency && contrast == .standard {
                    LinearGradient(colors: [.blue.opacity(0.13), .cyan.opacity(0.04), .clear, .indigo.opacity(0.08)],
                                   startPoint: .topLeading, endPoint: .bottomTrailing)
                }
            }
            .ignoresSafeArea()
    }
}

private struct DeskPanel: ViewModifier {
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast

    func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        let solid = reduceTransparency || contrast == .increased
        content
            .background(Color(nsColor: .controlBackgroundColor).opacity(solid ? 1 : 0.82))
            .clipShape(shape)
            .overlay(shape.strokeBorder(.primary.opacity(contrast == .increased ? 0.55 : 0.10)))
    }
}

private struct DeskGlass: View {
    var radius: CGFloat = 22
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        if reduceTransparency || contrast == .increased {
            shape.fill(Color(nsColor: .controlBackgroundColor))
                .overlay(shape.strokeBorder(.primary.opacity(contrast == .increased ? 0.65 : 0.20)))
        } else {
            #if compiler(>=6.2)
            if #available(macOS 26.0, *) {
                Color.clear.glassEffect(.regular, in: shape)
            } else {
                material(in: shape)
            }
            #else
            material(in: shape)
            #endif
        }
    }

    private func material(in shape: RoundedRectangle) -> some View {
        shape.fill(.regularMaterial)
            .overlay(shape.strokeBorder(.primary.opacity(0.12)))
            .shadow(color: .black.opacity(0.08), radius: 6, y: 2)
    }
}

private struct DeskActionBar: ViewModifier {
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast

    func body(content: Content) -> some View {
        content
            .padding(.horizontal, 14).padding(.vertical, 10)
            .background { DeskGlass() }
            .padding(.horizontal, 16).padding(.vertical, 12)
            .background {
                // Keep scrolling rows out of the margins of an opaque bar.
                if reduceTransparency || contrast == .increased { Color(nsColor: .windowBackgroundColor) }
            }
    }
}

private struct UpdateSearch: View {
    @Binding var query: String
    @FocusState private var focused: Bool

    var body: some View {
        HStack(spacing: 8) {
            Button { focused = true } label: {
                Image(systemName: "magnifyingglass").frame(width: 18, height: 22)
            }
            .keyboardShortcut("f")
            .help("Find an update (⌘F)")
            .accessibilityLabel("Focus search")

            TextField("Search updates", text: $query, prompt: Text("Search updates").foregroundColor(.secondary))
                .textFieldStyle(.plain)
                .focused($focused)
                .onExitCommand {
                    if query.isEmpty { focused = false } else { query = "" }
                }

            if !query.isEmpty {
                Button { query = ""; focused = true } label: {
                    Image(systemName: "xmark.circle.fill").frame(width: 22, height: 22)
                }.accessibilityLabel("Clear search").help("Clear search")
            } else if !focused {
                Text("⌘F").font(.callout).foregroundStyle(.secondary).accessibilityHidden(true)
            }
        }
        .buttonStyle(.plain)
        .padding(.horizontal, 12).frame(height: 36)
        .background {
            DeskGlass(radius: 18).contentShape(Capsule()).onTapGesture { focused = true }
        }
        .overlay {
            Capsule().strokeBorder(focused ? Color.accentColor : .primary.opacity(0.10),
                                   lineWidth: focused ? 2 : 1).allowsHitTesting(false)
        }
    }
}

private struct CheckAgainButton: View {
    @ObservedObject var desk: Desk
    @Environment(\.colorScheme) private var scheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var contrast

    var body: some View {
        let button = Button { Task { await desk.run() } } label: {
            Label("Check Again", systemImage: "arrow.clockwise")
                .font(.body.weight(.semibold))
                .foregroundStyle(scheme == .dark ? Color.white : Color.black)
                .padding(.horizontal, 5).frame(minHeight: 22)
        }
        .controlSize(.large).fixedSize()
        .keyboardShortcut("r")
        .help("Check local Homebrew data again (⌘R). This clears your selections.")

        #if compiler(>=6.2)
        if #available(macOS 26.0, *), !reduceTransparency, contrast == .standard {
            button.buttonStyle(.glass)
        } else {
            button.buttonStyle(.bordered)
        }
        #else
        button.buttonStyle(.bordered)
        #endif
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
            HStack(spacing: 7) {
                Text(package.installed).foregroundStyle(.secondary)
                Image(systemName: "arrow.right").foregroundStyle(.secondary).font(.caption)
                Text(package.target).fontWeight(.semibold)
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
                Label("Update queue", systemImage: "square.stack.3d.up").font(.title.bold())
                Spacer()
                Text("\(processed) of \(desk.queue.count) processed").monospacedDigit().foregroundStyle(.secondary)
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
                            }.font(.callout.weight(.medium))
                                .foregroundStyle(active ? Color.primary : .secondary)
                                .padding(.leading, 48)
                        }
                        .padding(.horizontal, 16).padding(.vertical, 10)
                        .background(active ? Color.accentColor.opacity(0.09) : .clear)
                        if item.key != desk.queue.last?.key { Divider() }
                    }
                }.modifier(DeskPanel())
            }
        }.padding([.top, .horizontal], 24)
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
                if let app, app.processIdentifier != ProcessInfo.processInfo.processIdentifier {
                    NSApp.terminate(nil)
                } else {
                    desk.restartFailed = true
                }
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
                if desk.checkingAppVersion {
                    Button("Cancel") { desk.stop() }
                        .keyboardShortcut(.cancelAction)
                        .disabled(desk.stopping || desk.running == nil)
                } else {
                    Text("Keep this window open. Building a new version can take several minutes.")
                        .foregroundStyle(.secondary)
                }
            } else if !desk.appError.isEmpty {
                Label(desk.appError, systemImage: "exclamationmark.triangle")
            } else if desk.needsRestart {
                Text(desk.restartFailed ? "Update installed. Quit and reopen Update Desk from ~/Applications." :
                        "Update installed. Restarting…")
            } else if let report = desk.appReport, let current = report.current {
                if let release = report.release {
                    Text("Version \(current) → \(release.version)\(release.beta ? " beta" : "")").font(.headline)
                    Label("Verified release signature", systemImage: "checkmark.seal.fill")
                    ScrollView {
                        Text(verbatim: release.notes).frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                    }.frame(maxHeight: 140).padding(12).modifier(DeskPanel())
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
            if desk.needsRestart && desk.restartFailed {
                Button("Quit Update Desk") { NSApp.terminate(nil) }
                    .keyboardShortcut(.defaultAction)
            } else if !desk.busy && !desk.needsRestart {
                HStack {
                    Spacer()
                    Button(desk.appReport?.release == nil ? "Done" : "Not now") {
                        desk.dismissAppUpdate()
                    }.keyboardShortcut(.cancelAction)
                    if desk.appReport?.release != nil {
                        Button("Install and Restart") {
                            Task {
                                await desk.checkApp(install: true)
                                if desk.needsRestart { restart() }
                            }
                        }.buttonStyle(.borderedProminent)
                    }
                }.controlSize(.large)
            }
        }.padding(24).frame(width: 460).fixedSize(horizontal: false, vertical: true)
            .background(DeskBackdrop())
            .interactiveDismissDisabled(desk.busy || desk.needsRestart)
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
        if desk.rows.isEmpty { return "Homebrew updates" }
        if available == 0 { return desk.rows.count == 1 ? "1 item needs review" : "\(desk.rows.count) items need review" }
        return "\(available) update\(available == 1 ? "" : "s") available"
    }

    @ViewBuilder
    func group(_ title: String, systemImage: String, _ packages: [Package], apps: Bool = false) -> some View {
        if !packages.isEmpty {
            let ids = Set(packages.map(\.key))
            let all = ids.isSubset(of: desk.selected)
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Image(systemName: systemImage).foregroundStyle(.secondary).accessibilityHidden(true)
                    Text(title).font(.headline)
                    Text(packages.count.formatted()).font(.callout.weight(.medium)).monospacedDigit().foregroundStyle(.secondary)
                    Spacer()
                    if apps && !desk.includeSelfUpdating {
                        Button(all ? (desk.search.isEmpty ? "Clear apps" : "Clear visible apps") : (desk.search.isEmpty ? "Select all apps" : "Select visible apps")) {
                            if all { desk.selected.subtract(ids) } else { desk.selected.formUnion(ids) }
                        }.buttonStyle(.link)
                    }
                }
                VStack(spacing: 0) {
                    ForEach(packages) { item in
                        if item.id != packages.first?.id { Divider().padding(.leading, 88) }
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
                                    .accessibilityLabel("Why is \(item.name) locked?")
                            }
                        }.padding(.horizontal, 14).padding(.vertical, 4)
                            .background(desk.selected.contains(item.id) ? Color.accentColor.opacity(0.08) : .clear)
                    }
                }.modifier(DeskPanel())
            }
        }
    }

    private var actionBar: some View {
        HStack(spacing: 10) {
            if desk.busy {
                ProgressView().controlSize(.small)
                Text(desk.activity).font(.callout).monospacedDigit().lineLimit(2)
            } else {
                let matches = visible
                let eligible = Set(matches.filter { !$0.held && !($0.app && desk.includeSelfUpdating) }.map(\.key))
                Button(desk.includeSelfUpdating ? (desk.search.isEmpty ? "Select all tools" : "Select visible tools") : (desk.search.isEmpty ? "Select All" : "Select Visible")) {
                    desk.selected.formUnion(eligible)
                }.disabled(eligible.isSubset(of: desk.selected))
                let hidden = desk.selected.subtracting(matches.map(\.key)).count
                Text(desk.selected.isEmpty ? "No updates selected" : (hidden == 0
                    ? "\(desk.selected.count) selected" : "\(desk.selected.count) selected · \(hidden) hidden"))
                    .foregroundStyle(.secondary).monospacedDigit()
                if !desk.selected.isEmpty { Button("Clear") { desk.selected.removeAll() }.buttonStyle(.link) }
            }
            Spacer()
            if desk.busy && !desk.showAppUpdate {
                Button(desk.stopButtonTitle) {
                    if desk.queue.isEmpty { desk.stop() } else { desk.confirmStop = true }
                }.disabled(desk.stopping || desk.running == nil)
            } else if !desk.busy {
                Button("Review updates") { Task { await desk.prepareReview() } }.buttonStyle(.borderedProminent)
                    .controlSize(.large).disabled(desk.selected.isEmpty)
            }
        }.modifier(DeskActionBar())
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 12) {
                Image(systemName: "arrow.triangle.2.circlepath")
                    .font(.system(size: 23, weight: .semibold))
                    .foregroundStyle(.white)
                    .frame(width: 46, height: 46)
                    .background(.blue.gradient, in: RoundedRectangle(cornerRadius: 13, style: .continuous))
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 4) {
                    Text(headline).font(.system(size: 24, weight: .bold))
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 5) {
                        if let date = desk.checked {
                            Text("Local Homebrew check · \(date.formatted(date: .omitted, time: .shortened))")
                        } else {
                            Text("Local Homebrew data")
                        }
                        Button { desk.showCheckInfo.toggle() } label: {
                            Image(systemName: "info.circle")
                        }
                        .buttonStyle(.plain).accessibilityLabel("How checks work")
                        .popover(isPresented: $desk.showCheckInfo) {
                            VStack(alignment: .leading, spacing: 8) {
                                Text("How checks work").font(.headline)
                                Text("Check Again looks for updates using the Homebrew data on this Mac. It clears your selections.")
                                Text("For the latest versions, run `brew update` in Terminal, then choose Check Again.")
                                    .textSelection(.enabled)
                            }.frame(width: 275, alignment: .leading).padding(16)
                        }
                    }.font(.callout).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
                Toggle("Include self-updating apps", isOn: $desk.includeSelfUpdating)
                    .toggleStyle(.switch).controlSize(.small)
                    .help("Include apps that may update themselves. Changing this clears your selections.")
                    .onChange(of: desk.includeSelfUpdating) { _ in Task { await desk.run() } }
            }
            HStack(spacing: 12) {
                UpdateSearch(query: $desk.search)
                CheckAgainButton(desk: desk)
            }
        }
        .padding(.horizontal, 24).padding(.top, 20).padding(.bottom, 16)
    }

    private var inventory: some View {
        let matches = visible
        return ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if desk.includeSelfUpdating {
                    Label("Select apps individually. Check the version in each app before replacing it.", systemImage: "info.circle")
                        .font(.callout).foregroundStyle(.secondary)
                }
                if !desk.outcomes.isEmpty {
                    Button("Last update · " + desk.summary) { desk.showingResults = true }
                        .buttonStyle(.link)
                }
                if !desk.recoveryNotice.isEmpty {
                    Label(desk.recoveryNotice, systemImage: "lock.fill")
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !desk.error.isEmpty {
                    Label(desk.error, systemImage: "exclamationmark.triangle")
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
                if matches.isEmpty && !desk.rows.isEmpty {
                    VStack(spacing: 8) {
                        Image(systemName: "magnifyingglass").font(.title).foregroundStyle(.secondary)
                        Text("No matching updates").font(.headline)
                        Button("Clear search") { desk.search = "" }.buttonStyle(.link)
                    }.frame(maxWidth: .infinity).padding(.vertical, 24)
                } else if desk.rows.isEmpty && desk.checked != nil && desk.error.isEmpty && !desk.busy {
                    VStack(spacing: 8) {
                        Image(systemName: "checkmark.circle.fill").font(.largeTitle).foregroundStyle(.green)
                        Text("You’re all caught up").font(.headline)
                        Text("Your local Homebrew list has no pending updates.").foregroundStyle(.secondary)
                    }.frame(maxWidth: .infinity).padding(.vertical, 30)
                }
                group("Apps", systemImage: "square.grid.2x2", matches.filter { $0.app && !$0.held }, apps: true)
                group("Developer tools", systemImage: "terminal", matches.filter { !$0.app && !$0.held })
                group("Needs review", systemImage: "lock", matches.filter(\.held))
                HStack {
                    Text("Homebrew software only").foregroundStyle(.secondary)
                    Spacer()
                    Button("Check app version…") { Task { await desk.checkApp() } }
                        .buttonStyle(.link).disabled(!desk.canCheckApp)
                        .help("Check for a new version of Update Desk")
                }.font(.callout)
            }.frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 24).padding(.vertical, 8)
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            if !desk.queue.isEmpty {
                UpdateQueue(desk: desk)
            } else {
                header.disabled(desk.busy)
                inventory.disabled(desk.busy)
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if desk.busy || available > 0 {
                actionBar
            }
        }
        .frame(minWidth: 600, minHeight: 460)
        .background(DeskBackdrop())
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
        .sheet(isPresented: Binding(get: { desk.showAppUpdate }, set: { if !$0 { desk.dismissAppUpdate() } })) {
            AppUpdateSheet(desk: desk)
        }
        .sheet(isPresented: $desk.showingResults) {
            VStack(alignment: .leading, spacing: 14) {
                Label("Update results", systemImage: "list.bullet.clipboard").font(.title2.bold())
                Text(desk.summary).font(.headline)
                if !desk.pinNotice.isEmpty { Text(desk.pinNotice).fontWeight(.medium) }
                if !desk.batchError.isEmpty { Text(desk.batchError).foregroundStyle(.secondary) }
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        let results = desk.outcomes.sorted { ($0.status == "Updated" ? 1 : 0) < ($1.status == "Updated" ? 1 : 0) }
                        ForEach(results) { result in
                            if result.id != results.first?.id { Divider() }
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(Package.displayName(result.key)).fontWeight(.semibold)
                                    Text(result.key).font(.caption).foregroundStyle(.secondary)
                                }
                                Spacer()
                                HStack(spacing: 5) {
                                    if result.status == "Updated" {
                                        Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
                                    } else if result.status == "Skipped" {
                                        Image(systemName: "forward.end").foregroundStyle(.secondary)
                                    } else {
                                        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
                                    }
                                    Text(result.status).fontWeight(.medium)
                                }.accessibilityElement(children: .combine)
                            }
                            Text(result.detail).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        }
                    }.padding(14).textSelection(.enabled)
                }.frame(height: min(300, CGFloat(desk.outcomes.count) * 85 + 20))
                    .modifier(DeskPanel())
                if desk.outcomes.contains(where: { ["Failed", "Interrupted", "Unverified"].contains($0.status) }) {
                    Text("Some changes may be partial. Check Homebrew before retrying.").font(.callout)
                }
                HStack { Spacer(); Button("Done") { desk.showingResults = false }.keyboardShortcut(.defaultAction) }
            }.padding(24).frame(width: 510).background(DeskBackdrop())
        }
        .sheet(isPresented: Binding(get: { !desk.review.isEmpty }, set: { if !$0 { desk.dismissReview() } })) {
            ReviewSheet(desk: desk)
        }
    }
}

struct ReviewSheet: View {
    @ObservedObject var desk: Desk

    private var blocked: Set<String> { Set(desk.dependencies.flatMap(\.requiredBy)) }

    private var confirmTitle: String {
        switch desk.resolutionChoice {
        case .relock: return "Update & Re-lock"
        case .unlock: return "Update & Keep Unlocked"
        case .skip: return blocked.count == desk.review.count ? "Skip All" : "Install Other Updates"
        case nil: return "Install updates"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Review \(desk.review.count) update\(desk.review.count == 1 ? "" : "s")").font(.title2.bold())
            Text("Save your work and close selected apps. Homebrew may change related software and run installers.")
                .foregroundStyle(.secondary)
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(desk.review) { item in PackageLine(package: item) }
                    if desk.review.contains(where: \.app) {
                        Text("Some apps update themselves. Check the installed versions before replacing them.")
                    }
                    if !desk.dependencies.isEmpty {
                        Divider()
                        Label("Resolve Dependencies", systemImage: "lock.fill").font(.headline)
                        Text("Homebrew has locked the tools below. Updating them can affect other programs. Re-locking protects the new versions and won’t restore older ones.")
                            .fixedSize(horizontal: false, vertical: true)
                        ForEach(desk.dependencies) { dependency in
                            VStack(alignment: .leading, spacing: 5) {
                                HStack {
                                    Text(Package.displayName("formula:" + dependency.name)).fontWeight(.semibold)
                                    Spacer()
                                    Text("\(dependency.installed) → \(dependency.target)").monospacedDigit()
                                }
                                Text("Needed by " + dependency.requiredBy.map(Package.displayName).joined(separator: ", "))
                                let others = dependency.affected.filter { !dependency.requiredBy.contains("formula:" + $0) }
                                if !others.isEmpty {
                                    Text("Also used by " + others.joined(separator: ", "))
                                        .foregroundStyle(.secondary).textSelection(.enabled)
                                }
                            }.font(.callout).padding(12).frame(maxWidth: .infinity, alignment: .leading)
                                .modifier(DeskPanel())
                        }
                    }
                }.padding(.trailing, 6)
            }.frame(height: desk.dependencies.isEmpty ? min(CGFloat(desk.review.count) * 74 + 44, 240) : 360)
            if !desk.dependencies.isEmpty {
                Picker("Choose how to handle the locks", selection: $desk.resolutionChoice) {
                    Text("Update & Re-lock (recommended)").tag(Optional(PinChoice.relock))
                    Text("Keep Unlocked for future updates").tag(Optional(PinChoice.unlock))
                    Text("Skip Blocked Updates (\(blocked.count))").tag(Optional(PinChoice.skip))
                }.pickerStyle(.radioGroup)
            }
            Divider()
            HStack {
                Spacer()
                Button("Cancel") { desk.dismissReview() }.keyboardShortcut(.cancelAction)
                Button(confirmTitle) { Task { await desk.installReview() } }
                    .buttonStyle(.borderedProminent)
                    .disabled(!desk.dependencies.isEmpty && desk.resolutionChoice == nil)
            }.controlSize(.large)
        }.padding(24).frame(width: 530).background(DeskBackdrop())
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
