import SwiftUI
import AppKit

struct Package: Codable, Identifiable {
    let key, installed, target, reason: String
    let held: Bool
    var id: String { key }
    var app: Bool { key.hasPrefix("cask:") }
    var token: String { String(key.drop(while: { $0 != ":" }).dropFirst()) }
    var name: String {
        let names = ["visual-studio-code": "Visual Studio Code", "vlc": "VLC",
                     "1password-cli": "1Password CLI", "gcloud-cli": "Google Cloud CLI",
                     "openclaw": "OpenClaw", "git": "Git", "node": "Node.js", "ffmpeg": "FFmpeg"]
        return names[token] ?? (app ? token.replacingOccurrences(of: "-", with: " ").capitalized : token)
    }
    var icon: NSImage? {
        guard app, !token.contains("/") else { return nil }
        let path = "/Applications/\(name).app"
        return FileManager.default.fileExists(atPath: path) ? NSWorkspace.shared.icon(forFile: path) : nil
    }
}

struct Outcome: Decodable, Identifiable {
    let key, status, detail: String
    var id: String { key }
}

struct UpdateEvent: Decodable {
    let key, stage: String
    let rate: Int64?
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
}

@MainActor
final class Lifecycle: NSObject, NSApplicationDelegate {
    static var installing = false

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if Self.installing {
            NSSound.beep()
            return .terminateCancel
        }
        return .terminateNow
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@MainActor
final class Desk: ObservableObject {
    @Published var search = ""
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
        ["Updated", "Skipped", "Failed", "Unverified"].compactMap { status in
            let count = outcomes.filter { $0.status == status }.count
            return count == 0 ? nil : "\(count) \(status.lowercased())"
        }.joined(separator: " · ")
    }
    @Published var checked: Date?
    var busy: Bool { !activity.isEmpty }
    var picks: [Package] { rows.filter { !$0.held && selected.contains($0.key) }.sorted { !$0.app && $1.app } }

    func run(_ approved: [Package]? = nil) async {
        guard !busy else { return }
        let installing = approved != nil
        Lifecycle.installing = installing
        defer {
            queue = []
            events = [:]
            Lifecycle.installing = false
            activity = ""
        }
        error = ""
        selected.removeAll()
        if let approved {
            queue = approved
            outcomes = []
            activity = "Checking selected versions…"
            do {
                let report = try await invoke(Request(action: "install", selection: approved))
                outcomes = try JSONDecoder().decode([Outcome].self, from: Data(report.utf8))
            } catch {
                self.error = (error as? Failure)?.message ?? "Couldn’t confirm the result. Check for partial changes."
            }
        }
        activity = installing ? "Refreshing update list…" : "Checking Homebrew…"
        do {
            let report = try await invoke(Request(action: "scan", selection: nil))
            rows = try JSONDecoder().decode([Package].self, from: Data(report.utf8))
            checked = Date()
        } catch {
            rows = []
            checked = nil
            let message = (error as? Failure)?.message ?? "Couldn’t read the Homebrew report."
            self.error = [self.error, message].filter { !$0.isEmpty }.joined(separator: " ")
        }
        if installing && !outcomes.isEmpty { showingResults = true }
    }

    struct Failure: Error { let message: String }

    private func invoke(_ request: Request) async throws -> String {
        guard let script = Bundle.main.url(forResource: "desk", withExtension: "py") else {
            throw Failure(message: "The updater is missing. Rebuild Update Desk.")
        }
        let input = Pipe(), output = Pipe(), process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        process.arguments = ["-I", "-B", script.path, "--window"]
        process.currentDirectoryURL = URL(fileURLWithPath: "/")
        process.environment = ["PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "en_US.UTF-8"]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = output
        let data = try JSONEncoder().encode(request)
        do { try process.run() } catch {
            throw Failure(message: "Couldn’t start Python. Check Apple’s Command Line Tools.")
        }
        let writer = input.fileHandleForWriting
        let send = Task.detached {
            defer { try? writer.close() }
            try writer.write(contentsOf: data)
        }
        var last = ""
        for try await line in output.fileHandleForReading.bytes.lines {
            last = line
            if request.action == "install", line.hasPrefix("{"),
               let event = try? JSONDecoder().decode(UpdateEvent.self, from: Data(line.utf8)),
               let item = queue.first(where: { $0.key == event.key }) {
                events[event.key] = event
                activity = event.active ? "\(item.name) · \(event.label)" : "Preparing next update…"
            } else if line == "Checking results…" {
                activity = line
            }
        }
        try await send.value
        process.waitUntilExit()
        guard process.terminationStatus == 0 else {
            let known = ["Homebrew", "Check ", "Cannot ", "Could not ", "Run as ", "Unexpected ",
                         "Updates ", "The selection", "formula phase", "cask phase", "Interrupted."]
            throw Failure(message: known.contains(where: { last.hasPrefix($0) }) ? last :
                "Couldn’t complete this request. Check Homebrew and Apple’s Command Line Tools before retrying.")
        }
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
            Text("Updates run one at a time. Speed is estimated during measurable downloads.")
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
        case "Pending": return "clock"
        default: return "circle"
        }
    }
}

struct Dashboard: View {
    @StateObject private var desk = Desk()
    private var visible: [Package] {
        desk.rows.filter { desk.search.isEmpty || $0.name.localizedCaseInsensitiveContains(desk.search) ||
            $0.key.localizedCaseInsensitiveContains(desk.search) }
    }
    private var available: Int { desk.rows.filter { !$0.held }.count }
    private var headline: String {
        if !desk.error.isEmpty && desk.checked == nil { return "Couldn’t refresh updates" }
        if desk.checked == nil { return "Checking for updates…" }
        if desk.rows.isEmpty { return "You’re up to date" }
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
                    if apps {
                        Button(all ? "Clear apps" : (desk.search.isEmpty ? "Select all apps" : "Select visible apps")) {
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
                            Text(headline).font(.system(size: 27, weight: .bold))
                            if let date = desk.checked {
                                Text("Checked \(date.formatted(date: .omitted, time: .shortened)) · \(desk.rows.count - available) for review")
                                    .foregroundStyle(.secondary)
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
                        Label("Only software managed by Homebrew is shown. Versions use local Homebrew metadata.", systemImage: "info.circle")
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
                    let eligible = Set(visible.filter { !$0.held }.map(\.key))
                    Button(desk.search.isEmpty ? "Select All" : "Select Visible") {
                        desk.selected.formUnion(eligible)
                    }.disabled(eligible.isSubset(of: desk.selected))
                    Text(desk.selected.isEmpty ? "No updates selected" : "\(desk.selected.count) selected").foregroundStyle(.secondary)
                    if !desk.selected.isEmpty { Button("Clear") { desk.selected.removeAll() }.buttonStyle(.link) }
                }
                Spacer()
                Button("Review updates") { desk.review = desk.picks }.buttonStyle(.borderedProminent)
                    .controlSize(.large).disabled(desk.busy || desk.selected.isEmpty)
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
        .task { await desk.run() }
        .interactiveDismissDisabled(desk.busy)
        .alert("Why is this locked?", isPresented: Binding(get: { desk.explanation != nil }, set: { if !$0 { desk.explanation = nil } })) {
            Button("OK") { desk.explanation = nil }
        } message: { Text(desk.explanation?.reason ?? "") }
        .sheet(isPresented: $desk.showingResults) {
            VStack(alignment: .leading, spacing: 14) {
                Text("Update results").font(.title2.bold())
                Text(desk.summary).font(.headline)
                ScrollView {
                    VStack(alignment: .leading, spacing: 10) {
                        ForEach(desk.outcomes.sorted { ($0.status == "Updated" ? 1 : 0) < ($1.status == "Updated" ? 1 : 0) }) { result in
                            Divider()
                            HStack {
                                Text(result.key).fontWeight(.semibold)
                                Spacer()
                                Text(result.status).fontWeight(.medium)
                                    .foregroundStyle(result.status == "Updated" ? Color.green : Color.orange)
                            }
                            Text(result.detail).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                        }
                    }.textSelection(.enabled)
                }.frame(height: min(300, CGFloat(desk.outcomes.count) * 85 + 20))
                if desk.outcomes.contains(where: { $0.status == "Failed" || $0.status == "Unverified" }) {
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

@main
struct UpdateDesk: App {
    @NSApplicationDelegateAdaptor(Lifecycle.self) var lifecycle
    var body: some Scene {
        Window("Update Desk", id: "desk") { Dashboard() }.defaultSize(width: 740, height: 720)
    }
}
