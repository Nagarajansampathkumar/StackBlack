import ServiceManagement
import SwiftUI
import WebKit

struct Site: Decodable, Identifiable {
  let name, path, php, node, url: String
  let running, ssl, exists: Bool
  let database: String?
  let redis: Bool?
  let reverbAvailable, reverbRunning: Bool?
  let reverbPort: Int?
  var id: String { name }
}
struct Service: Decodable, Identifiable {
  let port: Int
  let name, status: String
  var id: String { name }
}
struct RustTool: Decodable, Identifiable {
  let id, rust, cargo: String
  var label: String { "Rust \(rust) · \(id.replacingOccurrences(of: "-aarch64-apple-darwin", with: ""))" }
}
struct RustProject: Decodable, Identifiable {
  let id, path, tool, log: String
  let exists, running: Bool
  let exitCode: Int?
  var name: String { URL(fileURLWithPath: path).lastPathComponent }
  var status: String {
    if running { return "Cargo active" }
    if !exists { return "Missing Cargo.toml" }
    if let code = exitCode { return code == 0 ? "Finished" : "Exited (\(code))" }
    return "Stopped"
  }
}
struct ToolReport: Decodable {
  let versions, services, updates: [[String]]
  let notes: [String]
  let latest: String
}

struct Upgrade: Decodable, Identifiable {
  let id, group, name, old, new, note: String
  let enabled, bulk, pack, undo: Bool
  var multiple: Bool { enabled && !pack && !undo && name != "Homebrew" && !note.hasPrefix("Cold backup") }
  var versions: String { !enabled || new == old ? old : "\(old) → \(new)" }
}
private struct UpdateEvent: Decodable { let progress: String }
struct Snapshot: Decodable {
  let updates: [Upgrade]
  let checked: String
  let updateNotes, history: [String]
  var updateCount: Int { updates.filter { $0.enabled && !$0.undo }.count }
  let proxyRunning: Bool?
  let rustTools: [RustTool]
  let rustProjects: [RustProject]
  let rustDefault: String
  let sites: [Site]
  let php, node: [String]
  let defaultPHP, defaultNode, base, message: String
  let standard, mail: Bool
  let resolver: Bool?
  let fresh: Bool?
  let services: [Service]
  let databaseOptions: [DatabaseOption]
}
final class Model: ObservableObject {
  @Published var reports: [Page: ToolReport] = [:]
  @Published var inspecting = Set<Page>()
  func inspect(_ page: Page, updates: Bool = false) {
    guard inspecting.insert(page).inserted else { return }
    let executable = Bundle.main.resourceURL!.appendingPathComponent("supervisor")
    DispatchQueue.global(qos: .userInitiated).async {
      let task = Process(), pipe = Pipe()
      task.executableURL = executable
      task.arguments = ["--inspect", page.rawValue] + (updates ? ["--updates"] : [])
      task.standardOutput = pipe
      task.standardInput = FileHandle.nullDevice
      do {
        try task.run()
        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        task.waitUntilExit()
        let report = try JSONDecoder().decode(ToolReport.self, from: data)
        DispatchQueue.main.async {
          self.reports[page] = report
          self.inspecting.remove(page)
        }
      } catch {
        DispatchQueue.main.async {
          self.reports[page] = ToolReport(versions: [], services: [], updates: [],
            notes: ["Could not inspect \(page.rawValue). Refresh to retry."], latest: "")
          self.inspecting.remove(page)
        }
      }
    }
  }
  @Published var page: Page? = .sites
  @Published var data: Snapshot?
  private static let starsKey = "starredSites:" + (ProcessInfo.processInfo.environment["HB_HOME"] ?? "default")
  @Published private(set) var starred = Set(UserDefaults.standard.stringArray(forKey: Model.starsKey) ?? []) {
    didSet { UserDefaults.standard.set(starred.sorted(), forKey: Self.starsKey) }
  }
  func toggleStar(_ site: Site) {
    starred.formSymmetricDifference([site.id])
  }
  var timer: Timer?
  func create() {
    let panel = NSSavePanel()
    panel.title = "Create Laravel site"
    panel.nameFieldStringValue = "my-app"
    panel.prompt = "Create"
    panel.message =
      "Choose a new folder. Composer will download Laravel and run its project setup scripts. This can take several minutes."
    if panel.runModal() == .OK, let path = panel.url?.path { send("create", path) }
  }
  @Published var filterUpdates = ""
  @Published var progress = ""
  func reviewUpdates(_ search: String) {
    filterUpdates = search
    page = .updates
    if !busy { send("updateScan") }
  }
  func updateCheck() { reviewUpdates("Composer") }
  @Published var notice = ""
  @Published var busy = false
  @Published var onboarding = false
  var onboarded = false
  @Published var login = SMAppService.mainApp.status == .enabled
  func setLogin(_ enable: Bool) {
    do {
      if enable {
        try SMAppService.mainApp.register()
      } else {
        try SMAppService.mainApp.unregister()
      }
    } catch { notice = error.localizedDescription }
    login = SMAppService.mainApp.status == .enabled
    if SMAppService.mainApp.status == .requiresApproval {
      notice = "Allow StackBlack in System Settings → General → Login Items."
    }
  }
  let proc = Process(), input = Pipe(), output = Pipe()
  let queue = DispatchQueue(label: "engine")
  var buffer = Data()
  init() {
    proc.executableURL = Bundle.main.resourceURL!.appendingPathComponent("supervisor")
    timer = Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in
      guard let self, !self.busy, self.data != nil, self.proc.isRunning else { return }
      self.send("poll")
    }
    proc.standardInput = input
    proc.standardOutput = output
    do {
      try proc.run()
      send("init")
    } catch { notice = error.localizedDescription }
  }
  func send(_ args: String...) {
    let quiet = args.first == "poll"
    if !quiet {
      if args.first == "updateScan" || args.first == "updateApply" { progress = "Preparing…" }
      busy = true
      notice = ""
    }
    queue.async { [self] in
      do {
        try input.fileHandleForWriting.write(contentsOf: JSONEncoder().encode(args) + Data([10]))
        var result: Snapshot?
        while result == nil {
          while !buffer.contains(10) {
            let part = output.fileHandleForReading.availableData
            if part.isEmpty { throw CocoaError(.fileReadUnknown) }
            buffer.append(part)
          }
          let line = buffer.prefix(while: { $0 != 10 })
          buffer.removeFirst(line.count + 1)
          if let event = try? JSONDecoder().decode(UpdateEvent.self, from: line) {
            DispatchQueue.main.async { self.progress = event.progress }
          } else { result = try JSONDecoder().decode(Snapshot.self, from: line) }
        }
        guard let state = result else { return }
        DispatchQueue.main.async {
          self.data = state
          self.progress = ""
          if args.first == "updateApply" { self.reports.removeAll() }
          if !state.message.isEmpty { self.notice = state.message }
          if state.fresh == true && !self.onboarded { self.onboarding = true }
          if !quiet { self.busy = false }
        }
      } catch {
        DispatchQueue.main.async {
          self.progress = ""
          self.notice =
            "Engine unavailable. Close other instances and reopen StackBlack. \(error.localizedDescription)"
          self.busy = false
        }
      }
    }
  }
  func choose() -> URL? {
    let p = NSOpenPanel()
    p.canChooseDirectories = true
    p.canChooseFiles = false
    p.allowsMultipleSelection = false
    return p.runModal() == .OK ? p.url : nil
  }
}
private enum LocalMail {
  static let inbox = URL(string: "http://127.0.0.1:18025")!
  static let host = "127.0.0.1"
  static let port = "1025"
  static let configuration = "MAIL_MAILER=smtp\nMAIL_HOST=\(host)\nMAIL_PORT=\(port)"
}

private struct MailSetup: View {
  @State private var copied = false
  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      HStack {
        Label("SMTP Settings", systemImage: "server.rack").font(.headline)
        Spacer()
        Button(copied ? "Copied" : "Copy .env", systemImage: copied ? "checkmark" : "doc.on.doc") {
          NSPasteboard.general.clearContents()
          copied = NSPasteboard.general.setString(LocalMail.configuration, forType: .string)
        }.help("Copy Laravel mail settings").task(id: copied) {
          guard copied else { return }
          try? await Task.sleep(for: .seconds(2))
          if !Task.isCancelled { copied = false }
        }
      }
      Divider()
      LabeledContent("Host") { Text(LocalMail.host).monospaced().textSelection(.enabled) }
      LabeledContent("Port") { Text(LocalMail.port).monospaced().textSelection(.enabled) }
      LabeledContent("Authentication", value: "None")
      Divider()
      Text("For Laravel, paste the copied settings into your project’s .env file.")
        .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }.padding(18)
  }
}

private struct Inbox: NSViewRepresentable {
  enum Phase { case loading, ready, failed }
  @Binding var phase: Phase
  final class Coordinator: NSObject, WKNavigationDelegate {
    let phase: Binding<Phase>
    init(_ phase: Binding<Phase>) { self.phase = phase }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
      phase.wrappedValue = .ready
    }
    func webView(
      _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
      withError error: Error
    ) {
      if (error as NSError).code != NSURLErrorCancelled { phase.wrappedValue = .failed }
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
      if (error as NSError).code != NSURLErrorCancelled { phase.wrappedValue = .failed }
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { phase.wrappedValue = .failed }
  }
  func makeCoordinator() -> Coordinator { Coordinator($phase) }
  func makeNSView(context: Context) -> WKWebView {
    let w = WKWebView()
    w.navigationDelegate = context.coordinator
    w.load(URLRequest(url: LocalMail.inbox))
    return w
  }
  func updateNSView(_ view: WKWebView, context: Context) {}
  static func dismantleNSView(_ view: WKWebView, coordinator: Coordinator) {
    view.navigationDelegate = nil
    view.stopLoading()
  }
}

private struct MailPage: View {
  let running: Bool
  let toggle: () -> Void
  @State private var showSetup = false
  @State private var phase = Inbox.Phase.loading
  @State private var reloadID = UUID()
  private func reload() {
    phase = .loading
    reloadID = UUID()
  }
  var body: some View {
    if running {
      VStack(spacing: 0) {
        HStack(spacing: 12) {
          HStack(spacing: 6) {
            Circle().fill(.green).frame(width: 8, height: 8)
            Text("Listening").fontWeight(.medium)
            Text("\(LocalMail.host):\(LocalMail.port)").font(.callout.monospaced()).foregroundStyle(
              .secondary
            ).textSelection(.enabled)
          }
          Spacer()
          Button("SMTP Settings", systemImage: "slider.horizontal.3") { showSetup.toggle() }
            .popover(isPresented: $showSetup) { MailSetup().frame(width: 338) }
          Button("Open in Browser", systemImage: "safari") {
            NSWorkspace.shared.open(LocalMail.inbox)
          }
          .labelStyle(.iconOnly).help("Open inbox in browser")
          Divider().frame(height: 16)
          Button("Stop Mail", systemImage: "stop.fill", action: toggle)
        }.padding(.horizontal, 18).padding(.vertical, 10).background(.bar)
        Divider()
        ZStack {
          Inbox(phase: $phase).id(reloadID).opacity(phase == .ready ? 1 : 0).allowsHitTesting(
            phase == .ready)
          if phase == .loading { ProgressView("Opening inbox…") }
          if phase == .failed {
            ContentUnavailableView {
              Label("Can’t Open Inbox", systemImage: "envelope.badge")
            } description: {
              Text("Couldn’t connect to Mailpit on this Mac.")
            } actions: {
              Button("Try Again", action: reload)
            }
          }
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
      }.onReceive(NotificationCenter.default.publisher(for: .reloadInbox)) { _ in reload() }
    } else {
      GeometryReader { geometry in
        ScrollView {
          VStack(spacing: 26) {
            VStack(spacing: 10) {
              Image(systemName: "envelope.fill").font(.system(size: 46)).foregroundStyle(
                Color.accentColor
              ).accessibilityHidden(true)
              Text("Local Inbox").font(.title.bold())
              Text(
                "Preview emails from your projects on this Mac without sending them to real recipients."
              )
              .foregroundStyle(.secondary).multilineTextAlignment(.center).frame(maxWidth: 350)
              .fixedSize(horizontal: false, vertical: true)
              Button("Start Mail", systemImage: "play.fill", action: toggle)
                .buttonStyle(.borderedProminent).controlSize(.large).padding(.top, 6)
            }
            MailSetup().frame(maxWidth: 390).background(
              .background, in: RoundedRectangle(cornerRadius: 14)
            )
            .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(.separator.opacity(0.5)))
          }.padding(24).frame(maxWidth: .infinity, minHeight: geometry.size.height)
        }
      }
    }
  }
}
extension Notification.Name {
  fileprivate static let reloadInbox = Notification.Name("StackBlack.reloadInbox")
}

private struct PermissionStep: View {
  let title: String
  let detail: String
  let granted: Bool
  let actionLabel: String
  let action: () -> Void
  var body: some View {
    HStack(spacing: 12) {
      Image(systemName: granted ? "checkmark.circle.fill" : "circle")
        .font(.title2)
        .foregroundStyle(granted ? Color.green : Color.secondary)
      VStack(alignment: .leading, spacing: 2) {
        Text(title).fontWeight(.medium)
        Text(detail).font(.callout).foregroundStyle(.secondary)
          .fixedSize(horizontal: false, vertical: true)
      }
      Spacer()
      if !granted {
        Button(actionLabel, action: action).controlSize(.small)
      }
    }.padding(.vertical, 4)
  }
}

struct Onboarding: View {
  @ObservedObject var m: Model
  var body: some View {
    VStack(alignment: .leading, spacing: 18) {
      HStack(spacing: 12) {
        if let icon = NSImage(named: "StackBlack") ?? NSApp.applicationIconImage {
          Image(nsImage: icon).resizable().frame(width: 44, height: 44)
        }
        VStack(alignment: .leading, spacing: 2) {
          Text("Welcome to StackBlack").font(.title2.bold())
          Text("One-time setup. StackBlack asks for everything it needs up front, then stays out of your way.")
            .font(.callout).foregroundStyle(.secondary)
            .fixedSize(horizontal: false, vertical: true)
        }
      }
      Divider()
      PermissionStep(
        title: "Launch at login",
        detail: "Resume your sites, services, Reverb servers and Mail on this Mac. You can turn this off any time in Settings.",
        granted: m.login,
        actionLabel: "Allow"
      ) { m.setLogin(true) }
      PermissionStep(
        title: "Local .test domains",
        detail: "Optional. macOS will ask for your administrator password once to direct .test lookups to StackBlack. Skippable; the default .localhost addresses need no permission.",
        granted: m.data?.resolver == true,
        actionLabel: "Grant…"
      ) { m.send("permissions", "dns") }
      Divider()
      Text("macOS may ask for access when you choose a protected folder. For HTTPS, review your local certificate in Settings before trusting it in Keychain.")
        .font(.callout).foregroundStyle(.secondary)
        .fixedSize(horizontal: false, vertical: true)
      HStack {
        Button("Skip for now") { m.onboarded = true; m.onboarding = false; m.send("onboarded") }
        Spacer()
        Button("Finish") { m.onboarded = true; m.onboarding = false; m.send("onboarded") }.keyboardShortcut(.defaultAction)
          .buttonStyle(.borderedProminent)
      }
    }.padding(24).frame(width: 480)
  }
}
enum Page: String, CaseIterable, Identifiable {
  case sites = "Sites"
  case php = "PHP"
  case composer = "Composer"
  case python = "Python"
  case brew = "Homebrew"
  case caddy = "Caddy"
  case updates = "Updates"
  case rust = "Rust"
  case node = "Node.js"
  case services = "Services"
  case mail = "Mail"
  case settings = "Settings"
  var id: String { rawValue }
  var icon: String {
    switch self {
    case .sites: return "globe"
    case .php: return "chevron.left.forwardslash.chevron.right"
    case .python: return "terminal"
    case .brew: return "shippingbox.fill"
    case .caddy: return "network"
    case .updates: return "arrow.down.circle"
    case .rust: return "gearshape.2"
    case .node: return "hexagon"
    case .composer: return "shippingbox"
    case .services: return "server.rack"
    case .mail: return "envelope"
    case .settings: return "gearshape"
    }
  }
}
struct DatabaseOption: Decodable, Identifiable {
  let id, engine, name: String
}

private struct SiteDatabase: View {
  let site: Site
  let snapshot: Snapshot
  let apply: (String) -> Void
  @State private var pending: String?

  var body: some View {
    let key = site.database ?? ""
    let saved = snapshot.databaseOptions.first { $0.id == key }
    let engine = pending ?? saved?.engine ?? (key.isEmpty ? "" : "missing")
    let options = snapshot.databaseOptions.filter { $0.engine == engine }
      .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    let selected = saved?.engine == engine ? key : ""
    Section("Database") {
      Picker("Database Engine", selection: Binding(get: { engine }, set: { value in
        pending = value.isEmpty || saved?.engine == value ? nil : value
        if value.isEmpty && !key.isEmpty { apply("") }
      })) {
        Text("Project .env").tag("")
        if engine == "missing" { Text("Unavailable").tag("missing") }
        ForEach(snapshot.services.filter { $0.name.hasPrefix("PostgreSQL ") || $0.name.hasPrefix("MySQL ") }) {
          Text($0.name).tag($0.name)
        }
      }
      LabeledContent("Database Name") {
        Menu {
          ForEach(options) { option in
            Button { apply(option.id) } label: {
              if selected == option.id { Label(option.name, systemImage: "checkmark") }
              else { Text(option.name) }
            }
          }
        } label: {
          Text(options.first { $0.id == selected }?.name ?? (engine.isEmpty ? "Project .env" : options.isEmpty ? "No saved databases" : "Select database…"))
        }.fixedSize().disabled(options.isEmpty)
          .help("Selecting a database backs up and updates .env, then clears Laravel’s configuration cache.")
      }
    }.onChange(of: key) { _, _ in pending = nil }
  }
}

private enum AppBrand {
  static let logo: NSImage = {
    if let url = Bundle.main.url(forResource: "StackBlack", withExtension: "icns"),
      let image = NSImage(contentsOf: url) { return image }
    return NSApp.applicationIconImage
  }()
  static let menuIcon: NSImage = {
    // Optical-size version of the stack and broadcast arcs in icon.svg.
    let icon = NSImage(size: NSSize(width: 20, height: 18), flipped: true) { _ in
      NSColor.black.setStroke()
      let mark = NSBezierPath()
      mark.lineCapStyle = .round
      mark.lineJoinStyle = .round
      mark.lineWidth = 1.55
      mark.move(to: NSPoint(x: 1.5, y: 5.5))
      mark.line(to: NSPoint(x: 8.5, y: 2))
      mark.line(to: NSPoint(x: 15.5, y: 5.5))
      mark.line(to: NSPoint(x: 8.5, y: 9))
      mark.close()
      for y: CGFloat in [9.25, 13] {
        mark.move(to: NSPoint(x: 1.5, y: y))
        mark.line(to: NSPoint(x: 8.5, y: y + 3.5))
        mark.line(to: NSPoint(x: 15.5, y: y))
      }
      mark.stroke()
      for radius: CGFloat in [2.2, 4.6] {
        let arc = NSBezierPath()
        arc.lineCapStyle = .round
        arc.lineWidth = 1.2
        arc.appendArc(withCenter: NSPoint(x: 14, y: 5), radius: radius,
                      startAngle: -63, endAngle: -5)
        arc.stroke()
      }
      return true
    }
    icon.isTemplate = true
    icon.accessibilityDescription = "StackBlack"
    return icon
  }()
}

private struct UpdatesPage: View {
  @ObservedObject var m: Model
  let d: Snapshot
  @State private var selected = Set<String>()
  @State private var review: [Upgrade] = []
  @State private var digest = ""
  @State private var showHistory = false
  var chosen: [Upgrade] { d.updates.filter { selected.contains($0.id) && $0.multiple } }
  var compatible: [Upgrade] { d.updates.filter { $0.bulk } }
  var visible: [Upgrade] {
    d.updates.filter { item in
      m.filterUpdates.isEmpty || (item.group + " " + item.name).localizedCaseInsensitiveContains(m.filterUpdates)
    }.sorted { $0.enabled && !$1.enabled }
  }
  var folder: URL { URL(fileURLWithPath: d.base).appendingPathComponent("Updates") }
  var needsHash: Bool { review.first?.pack == true }
  func begin(_ items: [Upgrade]) { digest = ""; review = items }
  var controls: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Button("Check All Updates") { m.send("updateScan") }.buttonStyle(.borderedProminent)
        Button("Update Selected (\(chosen.count))…") { begin(chosen) }.disabled(chosen.isEmpty)
        Button("Update All Compatible (\(compatible.count))…") { begin(compatible) }.disabled(compatible.isEmpty)
        Spacer()
        Menu {
          Button("History & Logs") { showHistory = true }
          Button("Open Runtime Inbox") { NSWorkspace.shared.open(folder.appendingPathComponent("Inbox")) }
            .disabled(d.checked.isEmpty)
        } label: { Image(systemName: "ellipsis.circle") }.fixedSize().accessibilityLabel("Update actions")
      }
      HStack {
        TextField("Search updates and installed runtimes", text: $m.filterUpdates).textFieldStyle(.roundedBorder)
        if !m.filterUpdates.isEmpty { Button("Clear") { m.filterUpdates = "" } }
        Button("History") { showHistory = true }
      }
      Text("Compatible includes supported downloads, stable Rust and uv patches only. Homebrew packages require selection. Databases and local packs are individual only.")
        .font(.callout).foregroundStyle(.secondary)
      if !d.checked.isEmpty {
        Text("Checked \(d.checked) · \(d.updateCount) available · \(d.updateNotes.count) check issues").font(.caption)
      }
      ForEach(d.updateNotes, id: \.self) { Text($0).font(.caption).foregroundStyle(.orange).lineLimit(2) }
    }.padding()
  }
  func row(_ item: Upgrade) -> some View {
    HStack(spacing: 12) {
      Toggle(item.name, isOn: Binding(get: { selected.contains(item.id) }, set: { value in
        if value { selected.insert(item.id) } else { selected.remove(item.id) }
      })).labelsHidden().toggleStyle(.checkbox).disabled(!item.multiple)
      VStack(alignment: .leading, spacing: 3) {
        HStack { Text(item.name).fontWeight(.medium); Text(item.group).foregroundStyle(.secondary) }
        Text(item.note).font(.caption).foregroundStyle(.secondary)
      }
      Spacer()
      Text(item.versions).monospacedDigit().textSelection(.enabled)
      if item.enabled {
        Button(item.undo ? "Roll Back…" : "Update…") { begin([item]) }.buttonStyle(.bordered)
          .accessibilityLabel((item.undo ? "Roll Back " : "Update ") + item.name)
      } else { Text(item.pack ? "Local pack" : "—").foregroundStyle(.secondary) }
    }.padding(.vertical, 4)
  }
  var confirmation: some View {
    VStack(alignment: .leading, spacing: 16) {
      Text("Review Changes").font(.title2.bold())
      List(review) { item in
        VStack(alignment: .leading) {
          Text("\(item.group) · \(item.name)   \(item.versions)").fontWeight(.medium)
          Text(item.note).foregroundStyle(.secondary)
        }
      }.frame(height: 155)
      Text("Downloads and installs the listed items. Package managers may change dependencies. Running services may briefly stop and restart. Database updates require a local offline backup. External upgrades cannot be undone here. If a step fails, earlier changes remain.")
      if needsHash {
        Text("Only use a trusted StackBlack runtime pack. Enter the publisher’s independent SHA-256, not a checksum supplied by an untrusted archive.")
        TextField("Expected SHA-256", text: $digest).textFieldStyle(.roundedBorder)
      }
      HStack {
        Spacer()
        Button("Cancel") { review = [] }.keyboardShortcut(.cancelAction)
        Button(review.first?.undo == true ? "Confirm Rollback" : "Install Updates") {
          guard let data = try? JSONEncoder().encode(review.map(\.id)) else { return }
          review = []; selected.removeAll()
          m.send("updateApply", String(decoding: data, as: UTF8.self), digest.lowercased())
        }.buttonStyle(.borderedProminent).disabled(needsHash && (digest.count != 64 || !digest.allSatisfy(\.isHexDigit)))
      }
    }.padding(22).frame(width: 530)
  }
  var body: some View {
    VStack(spacing: 0) {
      controls
      Divider()
      if d.checked.isEmpty {
        ContentUnavailableView("Check for updates", systemImage: "arrow.down.circle",
          description: Text("Compare installed versions without installing anything."))
      } else if visible.isEmpty {
        ContentUnavailableView.search(text: m.filterUpdates)
      } else {
        List(visible) { row($0) }.listStyle(.inset)
      }
    }.sheet(isPresented: Binding(get: { !review.isEmpty }, set: { if !$0 { review = [] } })) { confirmation }
      .sheet(isPresented: $showHistory) {
        VStack(alignment: .leading) {
          Text("Update History").font(.headline)
          if d.history.isEmpty { Text("No installation attempts yet.") }
          List(d.history.indices, id: \.self) { i in Text(d.history[i]).textSelection(.enabled) }
          HStack {
            Button("Show Logs & Backups") { NSWorkspace.shared.open(folder) }
              .disabled(!FileManager.default.fileExists(atPath: folder.path))
            Spacer()
            Button("Done") { showHistory = false }.keyboardShortcut(.cancelAction)
          }
        }.frame(width: 560, height: 340).padding()
      }.onChange(of: d.checked) { selected.removeAll() }
  }
}

private struct UpdateCheck: View {
  @ObservedObject var m: Model
  let page: Page
  var body: some View {
    HStack {
      if m.inspecting.contains(page) {
        ProgressView().controlSize(.small)
        Text("Checking…").foregroundStyle(.secondary)
      } else if let latest = m.reports[page]?.latest, !latest.isEmpty {
        Text("Latest stable: \(latest)").monospacedDigit()
      } else {
        Text("No automatic upgrades").foregroundStyle(.secondary)
      }
      Spacer()
      Button("Review Updates…") { m.reviewUpdates(page.rawValue) }
      Button("Check for Updates") { m.inspect(page, updates: true) }
        .disabled(m.inspecting.contains(page))
    }
    if let report = m.reports[page] {
      ForEach(report.notes, id: \.self) { note in Text(note).foregroundStyle(.secondary) }
    }
  }
}

private struct ToolPage: View {
  @ObservedObject var m: Model
  let d: Snapshot
  let page: Page
  @State private var query = ""
  var report: ToolReport? { m.reports[page] }
  var routes: [Site] { d.sites.filter { $0.running } }
  var matches: [[String]] {
    (report?.updates ?? []).filter { query.isEmpty || $0[0].localizedCaseInsensitiveContains(query) }
  }
  func rows(_ items: [[String]]) -> some View {
    ForEach(items.indices, id: \.self) { index in
      let row = items[index]
      HStack {
        VStack(alignment: .leading, spacing: 3) {
          Text(row[0]).fontWeight(.medium)
          Text(row[1]).font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
        }
        Spacer()
        Text(row[2]).foregroundStyle(row[2] == "Started" ? Color.green : Color.secondary)
        if page == .brew && !row[0].contains(" · pinned") {
          Button("Review…") { m.reviewUpdates(row[0].hasPrefix("Homebrew ") ? "Homebrew" : row[0]) }
        } else if page == .python && row[2].hasPrefix("Update available") {
          Button("Review…") { m.reviewUpdates("Python") }
        }
      }.padding(.vertical, 3)
    }
  }
  var body: some View {
    Form {
      Section(page == .python ? "Installed Interpreters" : "Version") {
        if let report {
          rows(report.versions)
          if page == .python && report.versions.isEmpty { Text("No Python interpreters found.") }
        }
        UpdateCheck(m: m, page: page)
      }
      if page == .caddy {
        Section("Site Proxy") {
          LabeledContent("Caddy", value: d.proxyRunning == true ? "Running" : "Stopped")
          LabeledContent("Site ports", value: d.standard ? "HTTP 80 · HTTPS 443" : "HTTP 18080 · HTTPS 18443")
          Text("Caddy starts with the first site and stops with the last. The bundled binary is updated with StackBlack, not Homebrew.").foregroundStyle(.secondary)
          HStack {
            Button("Manage Sites") { m.page = .sites }
            let config = URL(fileURLWithPath: d.base).appendingPathComponent("Caddyfile")
            Button("Show Caddyfile") { NSWorkspace.shared.activateFileViewerSelecting([config]) }
              .disabled(!FileManager.default.fileExists(atPath: config.path))
          }
        }
        Section("Active Routes") {
          if routes.isEmpty { Text("No sites running.").foregroundStyle(.secondary) }
          ForEach(routes) { site in Text(site.url).textSelection(.enabled) }
        }
      } else if let report {
        Section(page == .python ? "Python Services · TCP Listeners" : "Homebrew Services") {
          rows(report.services)
          if report.services.isEmpty { Text("No services detected.").foregroundStyle(.secondary) }
          Text(page == .python
            ? "Shows your listening Python processes. Updates compare each interpreter with its own release series via endoflife.date. Apple Python is managed by macOS."
            : "These services are managed by Homebrew, separately from StackBlack. Package checks use the local Homebrew index without running brew update.")
            .font(.callout).foregroundStyle(.secondary)
        }
        if !report.updates.isEmpty {
          Section("Package Updates (\(report.updates.count))") {
            TextField("Filter packages", text: $query)
            if matches.isEmpty { Text("No matching packages.") }
            rows(matches)
          }
        }
      }
    }.formStyle(.grouped)
      .onAppear { if report == nil { m.inspect(page) } }
  }
}

private struct RustPage: View {
  @ObservedObject var m: Model
  let d: Snapshot
  @State private var removing: RustProject?

  func add() {
    if let url = m.choose() { m.send("rust", "add", url.path) }
  }
  var body: some View {
    Form {
      Section("Installed Toolchains") {
        UpdateCheck(m: m, page: .rust)
        if d.rustTools.isEmpty {
          Text("No Rust toolchains found. Install Rust and Cargo with rustup, then refresh (⌘R).")
          Link("Rust installation guide", destination: URL(string: "https://rustup.rs/")!)
        }
        ForEach(d.rustTools) { tool in
          HStack {
            Text(tool.label).help(tool.id)
            if tool.id.hasPrefix("stable-"), let latest = m.reports[.rust]?.latest, !latest.isEmpty {
              Text(tool.rust.compare(latest, options: .numeric) == .orderedAscending ? "Update available" : "Current")
                .font(.caption).foregroundStyle(.secondary)
            }
            if tool.id == d.rustDefault { Text("Default").foregroundStyle(.secondary) }
            Spacer()
            Text("Cargo \(tool.cargo)").monospacedDigit().foregroundStyle(.secondary)
          }
        }
      }
      Section {
        if d.rustProjects.isEmpty {
          ContentUnavailableView("No Rust projects", systemImage: "shippingbox",
            description: Text("Add a folder containing Cargo.toml. Linking does not run the project."))
        }
        ForEach(d.rustProjects) { project in
          row(project)
        }
      } header: {
        HStack {
          Text("Project Services")
          Spacer()
          Button("Add Rust Project…", systemImage: "plus", action: add)
            .buttonStyle(.borderedProminent).keyboardShortcut("o")
        }
      } footer: {
        Text("Start runs cargo run in the selected folder, including build scripts. Only start trusted projects. Cargo active includes compile time. Projects use their own port settings and stay stopped on relaunch.")
      }
    }.formStyle(.grouped)
      .alert(item: $removing) { p in
        Alert(title: Text("Remove \(p.name)?"), message: Text("Your project files will stay on disk."),
              primaryButton: .destructive(Text("Remove")) { m.send("rust", "remove", p.id) },
              secondaryButton: .cancel())
      }
  }
  func row(_ p: RustProject) -> some View {
    let available = d.rustTools.contains { $0.id == p.tool }
    return VStack(alignment: .leading, spacing: 8) {
      HStack {
        Text(p.name).font(.headline)
        Spacer()
        Text(p.status).foregroundStyle(p.running ? Color.green : Color.secondary)
        Button(p.running ? "Stop" : "Start") { m.send("rust", p.running ? "stop" : "start", p.id) }
          .disabled(!p.running && (!available || !p.exists))
        Menu {
          Button("Open Folder") { NSWorkspace.shared.open(URL(fileURLWithPath: p.path)) }
          Button("Remove Project…", role: .destructive) { removing = p }.disabled(p.running)
        } label: { Image(systemName: "ellipsis.circle") }
        .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize().accessibilityLabel("Project actions")
      }
      Text(p.path).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
      HStack {
        Picker("Toolchain", selection: Binding(get: { p.tool }, set: { m.send("rust", "select", p.id, $0) })) {
          if !available { Text(p.tool.isEmpty ? "Choose…" : "Unavailable: \(p.tool)").tag(p.tool) }
          ForEach(d.rustTools) { t in Text(t.label).tag(t.id) }
        }.disabled(p.running).fixedSize()
        Spacer()
        Button("View Log") { NSWorkspace.shared.open(URL(fileURLWithPath: p.log)) }
          .disabled(!FileManager.default.fileExists(atPath: p.log))
      }
    }.padding(.vertical, 6)
  }
}

struct Panel: View {
  @ObservedObject var m: Model
  let d: Snapshot
  var page: Page? { m.page }
  @State var query = ""
  @State var selection: String?
  @State var folder = ""
  @State var domain = ""
  @State var confirm = ""
  @State var service = ""
  @State var verb = ""
  @State var adding = false
  @State var alert = false
  @State var dnsAlert = false
  var filtered: [Site] {
    d.sites.filter {
      query.isEmpty || $0.name.localizedCaseInsensitiveContains(query)
        || $0.path.localizedCaseInsensitiveContains(query)
    }.sorted { lhs, rhs in
      let first = m.starred.contains(lhs.id)
      return first == m.starred.contains(rhs.id) ? lhs.name < rhs.name : first
    }
  }
  var running: Int { d.sites.filter { $0.running }.count }
  func dot(_ on: Bool) -> some View {
    Circle().fill(on ? Color.green : Color.secondary.opacity(0.4)).frame(width: 8, height: 8)
  }
  func reveal(_ path: String) { NSWorkspace.shared.open(URL(fileURLWithPath: path)) }
  func ask(_ message: String, _ key: String, _ action: String) {
    confirm = message
    service = key
    verb = action
    alert = true
  }
  @FocusState private var searching: Bool
  var current: Page { page ?? .sites }
  func linkSite() {
    guard let p = m.choose() else { return }
    folder = p.path
    domain = p.lastPathComponent.lowercased().replacingOccurrences(of: " ", with: "-")
    adding = true
  }
  func scan() { if let p = m.choose() { m.send("park", p.path) } }
  func destinations(_ pages: [Page]) -> some View {
    ForEach(pages) { p in
      Label(p.rawValue, systemImage: p.icon).tag(p)
    }
  }
  var sidebar: some View {
    List(selection: $m.page) {
      Section("Workspace") {
        Label("Sites", systemImage: Page.sites.icon).badge(d.sites.count).tag(Page.sites)
        destinations([.services, .caddy, .mail])
      }
      Section("Development") { destinations([.php, .node, .rust, .python, .brew, .composer]) }
      Section {
        Label("Updates", systemImage: Page.updates.icon).badge(d.updateCount).tag(Page.updates)
        destinations([.settings])
      }
    }.listStyle(.sidebar)
      .safeAreaInset(edge: .top, spacing: 0) {
        HStack(spacing: 7) {
          Image(nsImage: AppBrand.logo).resizable().scaledToFit()
            .frame(width: 38, height: 38).accessibilityHidden(true)
          Text("StackBlack").font(.title3.weight(.semibold)).lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 12).padding(.vertical, 8)
      }
      .safeAreaInset(edge: .bottom) {
        HStack(spacing: 8) {
          if m.busy { ProgressView().controlSize(.small) } else { dot(running > 0) }
          Text("\(running) of \(d.sites.count) running").font(.callout).monospacedDigit()
          Spacer()
          Menu {
            Button("Start All Sites") { m.send("all") }.disabled(running == d.sites.count)
            Button("Stop All Sites") { m.send("none") }.disabled(running == 0)
            Divider()
            Button("Start Reverb on all sites") { m.send("reverbAll") }
          } label: {
            Label("Site Actions", systemImage: "ellipsis.circle")
          }
          .labelStyle(.iconOnly).menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
          .disabled(m.busy)
        }.padding(14)
      }.navigationSplitViewColumnWidth(min: 184, ideal: 200, max: 240)
  }
  var body: some View {
    NavigationSplitView {
      sidebar
    } detail: {
      VStack(spacing: 0) {
        if !m.progress.isEmpty {
          HStack { ProgressView().controlSize(.small); Text(m.progress); Spacer() }.padding(12)
        }
        if !m.notice.isEmpty {
          HStack {
            ViewThatFits(in: .vertical) {
              Text(m.notice).textSelection(.enabled)
              ScrollView { Text(m.notice).textSelection(.enabled) }
            }.frame(maxHeight: 76)
            Spacer()
            Button {
              m.notice = ""
            } label: {
              Image(systemName: "xmark")
            }.buttonStyle(.plain).help("Dismiss")
          }.padding(12).background(.bar)
        }
        switch page ?? .sites {
        case .updates: UpdatesPage(m: m, d: d)
        case .sites: sites
        case .python, .brew, .caddy: ToolPage(m: m, d: d, page: current).id(current)
        case .rust: RustPage(m: m, d: d)
        case .mail: MailPage(running: d.mail) { m.send("mail") }.id(d.mail)
        default: options
        }
      }.disabled(m.busy)
        .navigationTitle(current.rawValue)
        .toolbar {
          ToolbarItemGroup(placement: .primaryAction) {
            if current == .mail && d.mail {
              Button("Reload Inbox", systemImage: "arrow.clockwise") {
                NotificationCenter.default.post(name: .reloadInbox, object: nil)
              }.keyboardShortcut("r").help("Reload inbox (⌘R)").disabled(m.busy)
            } else if current != .mail {
              Button("Refresh", systemImage: "arrow.clockwise") {
                if current == .updates { m.send("updateScan") }
                else if [.python, .brew, .caddy].contains(current) { m.inspect(current) }
                else { m.send("refresh") }
              }
                .keyboardShortcut("r").help("Refresh runtimes and services (⌘R)").disabled(m.busy)
            }
            if [.php, .node, .composer, .mail].contains(current) {
              Button("Updates…") { m.reviewUpdates(current == .node ? "Node" : current.rawValue) }.disabled(m.busy)
            }
            if current == .sites {
              Menu {
                Button("Link Existing Site…", systemImage: "link", action: linkSite)
                Button("Create Laravel Site…", systemImage: "plus.square", action: m.create)
                Divider()
                Button("Scan Folder…", systemImage: "folder.badge.plus", action: scan)
              } label: {
                Label("Add Site", systemImage: "plus")
              }
              .help("Link, create or scan for sites").disabled(m.busy)
            }
          }
        }
    }.sheet(isPresented: $adding) {
      VStack(alignment: .leading, spacing: 16) {
        Text("Link a local site").font(.title2.bold())
        Text(folder).foregroundStyle(.secondary)
        HStack {
          TextField("Site name", text: $domain)
          Text(d.standard ? ".test" : ".localhost").foregroundStyle(.secondary)
        }
        Text("Use letters, numbers and hyphens. The site starts automatically.").font(.callout)
          .foregroundStyle(.secondary)
        HStack {
          Spacer()
          Button("Cancel", role: .cancel) { adding = false }
          Button("Link") {
            m.send("add", domain.lowercased(), folder)
            selection = domain.lowercased()
            query = ""
            adding = false
          }.keyboardShortcut(.defaultAction).disabled(
            domain.range(
              of: "^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$", options: .regularExpression)
              == nil)
        }
      }.padding(24).frame(width: 440)
    }
    .alert(confirm, isPresented: $alert) {
      Button("Cancel", role: .cancel) {}
      Button(
        verb == "remove" ? "Unlink" : verb.capitalized, role: verb == "remove" ? .destructive : nil
      ) {
        if verb == "remove" { m.send("remove", service) } else { m.send("service", service, verb) }
      }
    }
  }
  func openSite(_ s: Site) {
    if s.running, let url = URL(string: s.url) { NSWorkspace.shared.open(url) }
  }
  func copyURL(_ s: Site) {
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(s.url, forType: .string)
  }
  func row(_ s: Site) -> some View {
    let starred = m.starred.contains(s.id)
    let action = starred ? "Unstar" : "Star"
    return HStack(spacing: 8) {
      dot(s.running).accessibilityLabel(s.running ? "Running" : "Stopped")
      VStack(alignment: .leading, spacing: 3) {
        Text(URL(string: s.url)?.host ?? s.name).fontWeight(.medium).lineLimit(1).truncationMode(
          .middle)
        Text(s.exists ? "PHP " + (s.php.isEmpty ? d.defaultPHP : s.php) : "Missing folder")
          .foregroundStyle(.secondary).font(.caption)
      }
      Spacer(minLength: 0)
      HStack(spacing: 3) {
        Button { m.toggleStar(s) } label: {
          Image(systemName: starred ? "star.fill" : "star")
            .foregroundStyle(starred ? Color(nsColor: .systemYellow) : Color.secondary)
            .frame(width: 24, height: 26).contentShape(Rectangle())
        }.buttonStyle(.plain).help("\(action) \(s.name)").accessibilityLabel("\(action) \(s.name)")
        Image(systemName: "lock.fill").foregroundStyle(.secondary)
          .frame(width: 16, height: 26).help("HTTPS enabled").opacity(s.ssl ? 1 : 0).accessibilityHidden(!s.ssl)
      }.font(.body)
    }.padding(.vertical, 5).contentShape(Rectangle()).contextMenu {
      Button(action + " Site", systemImage: starred ? "star.slash" : "star") { m.toggleStar(s) }
      Divider()
      Button("Open in Browser", systemImage: "safari") { openSite(s) }.disabled(!s.running)
      Button("Copy URL", systemImage: "doc.on.doc") { copyURL(s) }
      Divider()
      Button("Open in Finder", systemImage: "folder") { reveal(s.path) }.disabled(!s.exists)
      Button("Open in Terminal", systemImage: "terminal") { m.send("terminal", s.name) }.disabled(
        !s.exists)
    }
  }
  @ViewBuilder var sites: some View {
    if d.sites.isEmpty {
      ContentUnavailableView {
        Label("No Sites", systemImage: "globe")
      } description: {
        Text("Link a project folder or create a new Laravel site.")
      } actions: {
        Button("Link Existing Site…", action: linkSite).buttonStyle(.borderedProminent)
        Button("Create Laravel Site…", action: m.create)
      }
    } else {
      let results = filtered
      HSplitView {
        VStack(spacing: 0) {
          HStack(spacing: 6) {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField("Search sites", text: $query).textFieldStyle(.plain).focused($searching)
              .onExitCommand {
                query = ""
                searching = false
              }
            if !query.isEmpty {
              Button("Clear", systemImage: "xmark.circle.fill") { query = "" }.labelStyle(.iconOnly)
                .buttonStyle(.plain).foregroundStyle(.secondary)
            }
          }.padding(7).background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 8))
            .padding(10)
          List(results, selection: $selection) { s in row(s).tag(s.name) }.listStyle(.inset)
            .onChange(of: results.map(\.name), initial: true) { _, ids in
              if !ids.contains(selection ?? "") { selection = ids.first }
            }
        }.frame(minWidth: 205, idealWidth: 252, maxWidth: 340)
          .background(Color(nsColor: .textBackgroundColor))
          .onReceive(NotificationCenter.default.publisher(for: .findSite)) { _ in searching = true }
        if let s = results.first(where: { $0.name == selection }) ?? results.first {
          detail(s).id(s.name).frame(minWidth: 410, maxWidth: .infinity, maxHeight: .infinity)
        } else {
          ContentUnavailableView.search(text: query).frame(minWidth: 410, maxWidth: .infinity)
        }
      }
    }
  }
  func runtime(_ kind: String, _ s: Site? = nil) -> some View {
    let isPHP = kind == "php"
    let def = isPHP ? d.defaultPHP : d.defaultNode
    let current = isPHP ? s?.php : s?.node
    return Picker(
      isPHP ? "PHP" : "Node.js",
      selection: Binding(get: { current ?? def }, set: { m.send(kind, s?.name ?? "", $0) })
    ) {
      if s != nil { Text("Default · " + def).tag("") }
      ForEach(isPHP ? d.php : d.node, id: \.self) { Text($0).tag($0) }
    }
  }
  func detail(_ s: Site) -> some View {
    Form {
      Section {
        HStack(spacing: 12) {
          Image(systemName: "globe").font(.largeTitle).foregroundStyle(Color.accentColor)
          VStack(alignment: .leading, spacing: 5) {
            Text(s.name).font(.title2.bold()).lineLimit(1).truncationMode(.middle).textSelection(
              .enabled)
            HStack(spacing: 6) {
              dot(s.running)
              Text(s.running ? "Running" : "Stopped").foregroundStyle(.secondary)
            }
          }
          Spacer()
          if s.running {
            Button("Restart", systemImage: "arrow.clockwise") { m.send("restart", s.name) }
              .labelStyle(.iconOnly).help("Restart site")
            Button("Stop") { m.send("stop", s.name) }
            Button("Open") { openSite(s) }.buttonStyle(.borderedProminent).help("Open in browser")
          } else {
            Button("Start", systemImage: "play.fill") { m.send("start", s.name) }.buttonStyle(
              .borderedProminent
            ).disabled(!s.exists)
          }
        }.padding(.vertical, 5)
        HStack {
          Text(s.url).textSelection(.enabled).lineLimit(1).truncationMode(.middle).help(s.url)
          Spacer()
          Button("Copy URL", systemImage: "doc.on.doc") { copyURL(s) }.labelStyle(.iconOnly)
            .buttonStyle(.borderless).help("Copy URL")
        }
        Toggle(
          "Secure with SSL", isOn: Binding(get: { s.ssl }, set: { _ in m.send("ssl", s.name) }))
      }
      Section {
        runtime("php", s)
        runtime("node", s)
        Toggle(
          "Use StackBlack Redis",
          isOn: Binding(get: { s.redis ?? false }, set: { _ in m.send("redis", s.name) }))
      } header: {
        Text("Environment")
      } footer: {
        Text("PHP, Node and Redis settings apply without editing .env.")
      }
      SiteDatabase(site: s, snapshot: d) { m.send("database", s.name, $0) }.id(s.name)
      if s.reverbAvailable == true {
        Section {
          HStack(spacing: 10) {
            dot(s.reverbRunning == true)
            VStack(alignment: .leading, spacing: 2) {
              Text("Reverb WebSocket server")
              Text(s.reverbPort.map { "127.0.0.1:\(String($0)) · " + (s.reverbRunning == true ? "Running" : "Reserved") } ?? "Port assigned on first start").textSelection(.enabled)
                .font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            if s.reverbRunning == true {
              Button("Stop Reverb") { m.send("reverb", s.name, "stop") }
            } else {
              Button("Start Reverb") { m.send("reverb", s.name) }.buttonStyle(.borderedProminent)
            }
          }.padding(.vertical, 2)
        } header: {
          Text("Realtime")
        } footer: {
          Text(
            "This site keeps its port across stops and restarts. Unlinking the site releases its reservation."
          )
        }
      }
      Section("Project") {
        Label(s.path, systemImage: s.exists ? "folder" : "exclamationmark.triangle").textSelection(
          .enabled
        ).lineLimit(2).truncationMode(.middle).help(s.path)
        HStack {
          Button("Finder", systemImage: "folder") { reveal(s.path) }
          Button("Terminal", systemImage: "terminal") { m.send("terminal", s.name) }
          Spacer()
          Button("Check Versions") { m.send("versions", s.name) }
        }.disabled(!s.exists)
      }
      if !d.standard {
        Text("Preview uses .localhost on separate ports. For trusted HTTPS, see Settings.").font(
          .callout
        ).foregroundStyle(.secondary)
      }
      Section {
        Button("Unlink Site…", role: .destructive) {
          ask("Unlink \(s.name)? Project files and Herd links will be kept.", s.name, "remove")
        }
      }
    }.formStyle(.grouped).toggleStyle(.switch)
  }
  var options: some View {
    Form {
      if page == .services {
        Section("Development Services") {
          ForEach([Page.python, .brew, .caddy]) { item in
            HStack {
              Label(item.rawValue, systemImage: item.icon)
              Spacer()
              if item == .caddy { Text(d.proxyRunning == true ? "Running" : "Stopped").foregroundStyle(.secondary) }
              Button("View " + item.rawValue) { m.page = item }
            }
          }
          HStack {
            Label("Rust", systemImage: Page.rust.icon)
            Text("\(d.rustProjects.filter { $0.running }.count) active · \(d.rustProjects.count) linked")
              .foregroundStyle(.secondary)
            Spacer()
            Button("Manage Rust Projects…") { m.page = .rust }
          }
        }
        Section {
          ForEach(d.services) { x in
            HStack {
              dot(x.status == "started")
              VStack(alignment: .leading) {
                Text(x.name).fontWeight(.medium)
                Text(x.port == 0 ? "Private socket · original accounts" : "127.0.0.1 : \(String(x.port))")
                  .font(.caption.monospaced()).foregroundStyle(
                    .secondary)
              }
              if x.port != 0 && x.name != "DNSMasq" && x.status == "started" {
                Button("Credentials") {
                  NSWorkspace.shared.activateFileViewerSelecting([
                    URL(fileURLWithPath: d.base + "/services/" + x.name + "/password")
                  ])
                }
              }
              Spacer()
              Button("Updates…") { m.reviewUpdates(x.name) }
              Text(x.status.capitalized).foregroundStyle(.secondary)
              ForEach(x.status == "started" ? ["restart", "stop"] : ["start"], id: \.self) { v in
                Button(v.capitalized) {
                  ask("\(v.capitalized) local service \(x.name)?", x.name, v)
                }
              }
            }.padding(.vertical, 4)
          }
        } header: {
          Text("Local Services")
        } footer: {
          Text("Running services resume when StackBlack opens.")
        }
        Text(
          "PostgreSQL user: herdblack · database: postgres. MySQL user: root. Credentials reveals the private password file. Use CREATE EXTENSION postgis in each new spatial database."
        ).font(.callout).foregroundStyle(.secondary)
        if d.services.isEmpty { Text("No supported local services detected.") }
      } else if page == .settings {
        Section("StackBlack 0.5.0  ·  Apple Silicon") {
          HStack {
            Button("Setup guide") {
              reveal(Bundle.main.resourceURL!.appendingPathComponent("Setup.txt").path)
            }
            Button("Check Composer updates") { m.updateCheck() }
          }
        }
        Section("Permissions") {
          PermissionStep(
            title: "Launch at login",
            detail: "Resume sites, services, Reverb and Mail automatically.",
            granted: m.login,
            actionLabel: "Allow"
          ) { m.setLogin(true) }
          PermissionStep(
            title: "Local .test resolver",
            detail: "Administrator access for /etc/resolver/test. Optional.",
            granted: d.resolver == true,
            actionLabel: "Grant…"
          ) { m.send("permissions", "dns") }
          Button("Manage Login Items…") {
            NSWorkspace.shared.open(
              URL(string: "x-apple.systempreferences:com.apple.LoginItems-Settings.extension")!)
          }
        }
        Section("Startup") {
          Toggle(
            "Launch StackBlack at login", isOn: Binding(get: { m.login }, set: { m.setLogin($0) }))
          Text(
            "New sites start as soon as you link them. Start a previously imported site once to restore it on launch. Stop excludes it from future launches. Running services, Reverb servers and Mail resume as well. Closing the window keeps everything running."
          ).foregroundStyle(.secondary)
        }
        Section("Local Domains") {
          Toggle(
            "Use standard .test domains on ports 80 and 443",
            isOn: Binding(get: { d.standard }, set: { _ in m.send("standard") })
          ).disabled(running > 0)
          Text(
            "Stop all sites first. Start DNSMasq in Services, configure .test below and enable standard mode. Start your site again. Ports 80 and 443 must be free."
          ).foregroundStyle(.secondary)
          HStack {
            Button("Configure .test DNS…") { dnsAlert = true }.disabled(
              !d.services.contains { $0.name == "DNSMasq" && $0.status == "started" }
            )
            .alert("Use StackBlack for all .test domains?", isPresented: $dnsAlert) {
              Button("Cancel", role: .cancel) {}
              Button("Configure DNS") { m.send("configureDNS") }
            } message: {
              Text(
                "macOS will ask for administrator approval. This backs up any previous /etc/resolver/test to /etc/stackblack-test-backup-<timestamp> and directs .test lookups to 127.0.0.1 port 15353. Other DNS domains are unchanged. Keep DNSMasq running."
              )
            }
            Button("Check DNS") { m.send("checkDNS") }
          }
          Button("Import missing Herd links") { m.send("import") }
        }
        Section("Local Certificate Authority") {
          Text(
            "Start a secure site to generate the root certificate. Trust it manually in Keychain Access only if you want macOS to accept certificates signed by this local CA."
          ).foregroundStyle(.secondary)
          let cert = d.base + "/caddy/pki/authorities/local/root.crt"
          Button("Show root certificate") {
            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: cert)])
          }.disabled(!FileManager.default.fileExists(atPath: cert))
          Button("Show logs and settings") { reveal(d.base) }
        }
      } else {
        Section("Project Environment") {
          if page != .node { runtime("php") }
          if page == .node { runtime("node") }
          Text(
            page == .composer
              ? "Composer uses the selected PHP runtime. Open a site's Terminal to run composer install or update in that project."
              : "Defaults apply to unpinned sites and StackBlack terminals. Your system PATH is unchanged."
          ).foregroundStyle(.secondary)
          HStack {
            Button("Check versions") { m.send("versions") }
            Button("Open Terminal") { m.send("terminal") }
          }
          if page == .composer { Button("Check for Composer Updates…") { m.updateCheck() } }
        }
        if page != .composer {
          Section("Installed Runtimes") {
            ForEach(page == .php ? d.php : d.node, id: \.self) { x in
              HStack {
                Text(x)
                Spacer()
                if x == (page == .php ? d.defaultPHP : d.defaultNode) {
                  Label("Default", systemImage: "checkmark").foregroundStyle(Color.accentColor)
                }
              }
            }
          }
        }
      }
    }.formStyle(.grouped).toggleStyle(.switch)
  }
}
@main struct StackBlack: App {
  @StateObject var m = Model()
  var body: some Scene {
    Window("StackBlack", id: "main") {
      Group {
        if let d = m.data {
          Panel(m: m, d: d)
        } else if !m.notice.isEmpty {
          Text(m.notice)
        } else {
          ProgressView("Discovering local environments…")
        }
      }.frame(minWidth: 900, minHeight: 570)
        .sheet(isPresented: $m.onboarding) { Onboarding(m: m) }
    }.defaultSize(width: 1100, height: 720)
      .commands { WorkspaceCommands(m: m) }
    MenuBarExtra {
      MenuContent(m: m)
    } label: {
      Image(nsImage: AppBrand.menuIcon).renderingMode(.template).accessibilityLabel("StackBlack")
    }
  }
}
struct WorkspaceCommands: Commands {
  @ObservedObject var m: Model
  @Environment(\.openWindow) private var open
  var body: some Commands {
    CommandGroup(after: .appSettings) {
      Button("Settings…") {
        m.page = .settings
        open(id: "main")
      }.keyboardShortcut(",")
    }
    CommandGroup(replacing: .newItem) {
      Button("Create Laravel Site…") {
        m.page = .sites
        open(id: "main")
        m.create()
      }.keyboardShortcut("n").disabled(m.busy)
    }
    CommandGroup(after: .textEditing) {
      Button("Find Site…") { NotificationCenter.default.post(name: .findSite, object: nil) }
        .keyboardShortcut("f").disabled(m.page != .sites)
    }
  }
}
extension Notification.Name { static let findSite = Notification.Name("StackBlack.findSite") }
struct MenuContent: View {
  @ObservedObject var m: Model
  @Environment(\.openWindow) var open
  func show(_ page: Page) {
    m.page = page
    open(id: "main")
    NSApp.activate(ignoringOtherApps: true)
  }
  func status(_ name: String, _ on: Bool) -> some View {
    Label(name, systemImage: on ? "circle.fill" : "circle")
  }
  var body: some View {
    Button {
      show(.sites)
    } label: {
      Label("Sites", systemImage: "globe")
    }.keyboardShortcut("1")
    Button {
      show(.sites)
      DispatchQueue.main.async { m.create() }
    } label: {
      Label("Create New Site…", systemImage: "plus.square")
    }.keyboardShortcut("n").disabled(m.busy)
    Button {
      show(.mail)
    } label: {
      Label("Mail", systemImage: "envelope")
    }
    Button {
      if let d = m.data { NSWorkspace.shared.open(URL(fileURLWithPath: d.base + "/engine.log")) }
    } label: {
      Label("Logs", systemImage: "doc.text")
    }
    Button("Rust Projects") { show(.rust) }
    Button {
      show(.services)
    } label: {
      Label("Services", systemImage: "server.rack")
    }
    if let d = m.data {
      let live = d.sites.filter { $0.running }
      Divider()
      Section("Local stack") {
        status("Caddy  ·  \(live.count) sites", !live.isEmpty)
        status("DNSMasq", d.services.contains { $0.name == "DNSMasq" && $0.status == "started" })
        let fpms = Array(Set(live.map { $0.php.isEmpty ? d.defaultPHP : $0.php })).sorted()
        if fpms.isEmpty { status("FPM-" + d.defaultPHP, false) }
        ForEach(fpms, id: \.self) { status("FPM-" + $0, true) }
        Button(live.isEmpty ? "Start all sites" : "Stop all sites") {
          m.send(live.isEmpty ? "all" : "none")
        }.disabled(m.busy)
        Button(d.mail ? "Stop Mailpit" : "Start Mailpit") { m.send("mail") }.disabled(m.busy)
      }
      Divider()
      Picker("PHP", selection: Binding(get: { d.defaultPHP }, set: { m.send("php", "", $0) })) {
        ForEach(d.php, id: \.self) { v in Text("PHP " + v).tag(v) }
      }.pickerStyle(.inline).disabled(m.busy)
      Menu("Node.js  ·  " + d.defaultNode) {
        Picker(
          "Node.js", selection: Binding(get: { d.defaultNode }, set: { m.send("node", "", $0) })
        ) { ForEach(d.node, id: \.self) { Text($0).tag($0) } }.pickerStyle(.inline)
      }
      Divider()
      Button("Open configuration files") { NSWorkspace.shared.open(URL(fileURLWithPath: d.base)) }
      Button("Open Terminal") { m.send("terminal") }
    }
    Button("Settings…") { show(.settings) }.keyboardShortcut(",")
    Button("Check Composer updates…") {
      show(.composer)
      m.updateCheck()
    }
    Divider()
    Button("Quit StackBlack") { NSApp.terminate(nil) }.keyboardShortcut("q").disabled(!m.progress.isEmpty)
  }
}