import AppKit
import SwiftUI

struct HomePage: View {
    @EnvironmentObject var model: Model
    @State private var chosen = GameCatalog.all[0]
    @State private var didChooseInitialGame = false
    @State private var gamePage: String?
    @State private var launches = 0
    @AppStorage(CaseOpening.key) private var caseOpening = CaseOpening.book.rawValue
    @State private var slowMotion = 1
    @AppStorage("depthLayers") private var depthLayers = false
    @AppStorage("depthReach") private var depthReach = 0.05

    private let order = GameCatalog.all
    private var picturePaths: [String] {
        order.compactMap { game in GameCard.artwork(for: game, app: model.installed.first { $0.game == game })?.path }
    }
    private var selected: String { order.contains(chosen) ? chosen : order[0] }
    private var center: Binding<Int> {
        Binding(get: { order.firstIndex(of: selected) ?? 0 }, set: { chosen = order[$0] })
    }

    private func chooseFirst() {
        if let built = model.homeGame {
            chosen = built
            didChooseInitialGame = true
            model.homeGame = nil
            return
        }
        guard !didChooseInitialGame, model.installedLoaded else { return }
        guard let first = order.first(where: { game in model.installed.contains { $0.game == game } }) else { return }
        chosen = first
        didChooseInitialGame = true
    }

    private func open(_ game: String) {
        guard model.installedLoaded, !model.installed.contains(where: { $0.game == game }) else { return }
        model.buildGame(game)
    }

    private var jobGame: String {
        if let running = model.updating {
            return model.installed.first { $0.app == running }?.game.map(T.gameName)
                ?? (running as NSString).lastPathComponent
        }
        return model.plan?.game.map(T.gameName) ?? ""
    }

    var body: some View {
        ScrollView(.vertical, showsIndicators: false) {
            VStack(alignment: .leading, spacing: 18) {
                HStack(spacing: 14) {
                    Image(nsImage: NSApp.applicationIconImage).resizable().frame(width: 56, height: 56)
                    VStack(alignment: .leading, spacing: 2) {
                        Text("MNG Launcher").font(.largeTitle.weight(.bold))
                        Text(T.homeSubtitle).foregroundStyle(.secondary)
                    }
                    Spacer()
                    LauncherUpdateButton()
                }
                LauncherUpdateFailure()
                let cases = order
                CoverFlow(count: cases.count, index: center, launches: launches, name: { T.gameName(cases[$0]) },
                          arrows: false, opening: CaseOpening(rawValue: caseOpening) ?? .book,
                          inside: { i in
                              let game = cases[i]
                              return GameCard.artwork(for: game, app: model.installed.first { $0.game == game })?.picture
                          },
                          cartridge: { i in model.installed.contains { $0.game == cases[i] } },
                          slow: Paths.isRelease ? 1 : Double(slowMotion)) { i in
                    let game = cases[i]
                    GameCard(game: game, app: model.installed.first { $0.game == game }, loading: !model.installedLoaded,
                             selected: false, cover: true, tap: {})
                } spine: { i in
                    CaseSpine(game: cases[i])
                } back: { i, live in
                    let game = cases[i]
                    CaseBack(title: T.gameName(game)) {
                        if let app = model.installed.first(where: { $0.game == game }) {
                            GameActions(app: app, section: $gamePage, live: live) { launches += 1 }.id(app.app)
                        } else {
                            EmptyBack(ready: model.installedLoaded, live: live) { open(game) }
                        }
                    }
                } detail: { i, live in
                    let game = cases[i]
                    if let app = model.installed.first(where: { $0.game == game }) {
                        GameActions(app: app, section: $gamePage, live: live, wide: true) { launches += 1 }.id(app.app)
                    } else {
                        EmptyBack(ready: model.installedLoaded, live: live, wide: true, name: T.gameName(game)) { open(game) }
                    }
                }
                .overlay(alignment: .bottomTrailing) {
                    if !Paths.isRelease {
                        CoverFlowDebugControls(depthLayers: $depthLayers, depthReach: $depthReach, slowMotion: $slowMotion)
                            .padding(12)
                    }
                }
                .environment(\.depthLayers, !Paths.isRelease && depthLayers)
                .environment(\.depthReach, Paths.isRelease ? DepthReachKey.defaultValue : CGFloat(depthReach))
                if let error = model.installedError {
                    Label(T.appsScanFailed(error), systemImage: "exclamationmark.triangle").foregroundStyle(.orange)
                        .textSelection(.enabled)
                }
                let shown = model.installed.first(where: { $0.game == selected })
                // a page the back opened (按键, 存储…): too big for a case, so under it; pressed again or ✕, it closes
                if let app = shown, let id = gamePage, model.pageApps.contains(where: { $0.app == app.app }) {
                    GroupBox {
                        VStack(alignment: .leading, spacing: 10) {
                            HStack {
                                Text(T.gamePages.first { $0.0 == id }?.1 ?? id).font(.title3.weight(.semibold))
                                Spacer()
                                Button { gamePage = nil } label: { Image(systemName: "xmark.circle.fill").font(.title3) }
                                    .buttonStyle(.plain).foregroundStyle(.secondary)
                            }
                            GamePage(id: id, app: app.app)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading).padding(6)
                    }
                    .id(app.app + id)
                }
                if let app = shown, model.updating == app.app {
                    GroupBox { ActionSection(updateOnly: true).frame(maxWidth: .infinity, alignment: .leading).padding(6) }
                }
                // an update running for another game, or one another program started: its progress shows here too, until
                // it ends well or is cancelled (the game opened, or the player chose so); a failure stays, with its log
                if let running = model.updating, running != shown?.app, model.phase != .done, model.phase != .cancelled {
                    GroupBox {
                        VStack(alignment: .leading, spacing: 10) { Text(jobGame).font(.title3.weight(.semibold)); ActionSection(updateOnly: true) }
                            .frame(maxWidth: .infinity, alignment: .leading).padding(6)
                    }
                }
                if model.updating == nil, model.jobRunning {
                    GroupBox {
                        VStack(alignment: .leading, spacing: 10) { Text(jobGame).font(.title3.weight(.semibold)); ActionSection() }
                            .frame(maxWidth: .infinity, alignment: .leading).padding(6)
                    }
                }
            }
            .padding(24)
        }
        .onAppear(perform: chooseFirst)
        .onChange(of: selected) { gamePage = nil }   // another game in the middle: its own pages start closed
        .onChange(of: model.installed) { chooseFirst() }
        // every built game's switches read before its case opens (GameCardState.preload): the middle case's first
        .task(id: model.installed.map(\.app)) {
            let middle = model.installed.first { $0.game == selected }.map { [$0.app] } ?? []
            await GameCardState.preload(middle + model.installed.map(\.app))
        }
        .task(id: selected) {
            if let app = model.installed.first(where: { $0.game == selected })?.app { await GameCardState.preload([app]) }
        }
        // Prepare the case pictures in order, starting with the middle one, after a game is built.
        .task(id: picturePaths) {
            DepthScenes.shared.prepare(DepthScenes.outwards(picturePaths, from: order.firstIndex(of: selected) ?? 0))
        }
        .onChange(of: model.installedLoaded) { chooseFirst() }
    }
}

struct GameCard: View {
    let game: String
    let app: InstalledReport.App?
    let loading: Bool
    let selected: Bool
    /// A case's front in the Cover Flow: the red band and the picture (the name is written under the middle case).
    var cover = false
    let tap: () -> Void

    // Cache the icon path to avoid rereading Info.plist on each animation frame.
    @MainActor private static var iconPaths: [String: (stamp: Date?, path: String)] = [:]

    @MainActor static func artwork(for game: String, app: InstalledReport.App?) -> CoverImages.Cover? {
        let localCover = Bundle.main.url(forResource: game, withExtension: "jpg", subdirectory: "LocalCovers")
        let covers = CoverImages.shared
        return covers.cover(at: localCover?.path) ?? covers.cover(at: appIconPath(of: app))
    }

    @MainActor private static func appIconPath(of app: InstalledReport.App?) -> String? {
        guard let app else { return nil }
        let bundle = URL(fileURLWithPath: app.app)
        let plist = bundle.appendingPathComponent("Contents/Info.plist")
        let stamp = (try? FileManager.default.attributesOfItem(atPath: plist.path))?[.modificationDate] as? Date
        if let known = Self.iconPaths[app.app], known.stamp == stamp { return known.path }
        let info = NSDictionary(contentsOf: plist)
        let name = (info?["CFBundleIconFile"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "AppIcon"
        let file = (name as NSString).pathExtension.isEmpty ? name + ".icns" : name
        let path = bundle.appendingPathComponent("Contents/Resources").appendingPathComponent(file).path
        Self.iconPaths[app.app] = (stamp, path)
        return path
    }

    /// The picture decoded once and its blurred backdrop made once (CoverArt.swift CoverImages, shared with the iPhone).
    private var art: CoverImages.Cover? { Self.artwork(for: game, app: app) }
    private var picture: NSImage? { art?.picture }

    var body: some View {
        if cover { coverBody } else { cardBody }
    }

    /// The picture on a case's front in the Cover Flow (CoverFlow handles the clicks: it knows which case is where); the
    /// front itself is CoverArt.swift's CoverFront, shared with the iPhone / iPad Launcher.
    private var coverBody: some View {
        let art = art
        return CoverFront(game: game, picture: art?.picture, picturePath: art?.path) {
            ZStack {
                if loading {
                    ProgressView().controlSize(.small).tint(.white)
                } else {
                    VStack(spacing: 10) {
                        Image(systemName: "plus").font(.system(size: 36, weight: .semibold)).foregroundStyle(.white)
                            .frame(width: 76, height: 76).background(.white.opacity(0.22), in: Circle())
                        Text(T.gameName(game)).font(.callout.weight(.semibold)).foregroundStyle(.white)
                            .multilineTextAlignment(.center).padding(.horizontal, 12)
                    }
                }
            }
        }
    }

    private var cardBody: some View {
        Button(action: tap) {
            // The text sets the card's size; the picture sits behind it so a wide picture can't widen the card.
            VStack(alignment: .leading, spacing: 4) {
                Text(T.gamePlatforms(game)).font(.caption2.weight(.medium)).foregroundStyle(.white.opacity(0.85))
                Text(T.gameName(game)).font(.title3.weight(.semibold)).foregroundStyle(.white)
                Spacer()
                if loading {
                    Spacer()
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small).tint(.white)
                        Text(T.findingApps).font(.callout.weight(.medium)).foregroundStyle(.white)
                    }
                } else if app == nil {
                    HStack { Spacer()
                        Image(systemName: "plus").font(.system(size: 40, weight: .semibold)).foregroundStyle(.white)
                            .frame(width: 84, height: 84).background(.white.opacity(0.22), in: Circle())
                        Spacer() }
                    Spacer()
                    Text(T.addGame).font(.callout.weight(.medium)).foregroundStyle(.white)
                } else {
                    HStack(alignment: .bottom) {
                        Spacer()
                        Image(systemName: "chevron.right").font(.caption.weight(.bold)).foregroundStyle(.black)
                            .frame(width: 26, height: 26).background(.white.opacity(0.9), in: Circle())
                    }
                }
            }
            .padding(16)
            .frame(width: 230, height: 300, alignment: .topLeading)
            .background {
                ZStack {
                    if let picture {
                        Image(nsImage: picture).resizable().scaledToFill()
                    } else {
                        LinearGradient(colors: T.gameColors(game), startPoint: .topLeading, endPoint: .bottomTrailing)
                    }
                    LinearGradient(colors: [.black.opacity(0.55), .clear], startPoint: .top, endPoint: .center)
                }
            }
            .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous)
                .stroke(selected ? Color.accentColor : .clear, lineWidth: 3))
            .contentShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
            .shadow(color: .black.opacity(0.18), radius: 8, y: 4)
        }
        .buttonStyle(.plain)
        .help(loading ? T.findingApps : (app?.app ?? T.addGameHelp(T.gameName(game))))
    }
}

/// Share the start status and switches between the live case, its drawn copy, and its reflection.
@MainActor final class GameCardState: ObservableObject {
    private static var cards: [String: GameCardState] = [:]
    static func of(_ app: String) -> GameCardState {
        if let card = cards[app] { return card }
        let card = GameCardState()
        cards[app] = card
        return card
    }
    @Published var gpu = "checking"   // MetalFX frame interpolation on this GPU (Tears of the Kingdom, Breath of the Wild)
    @Published var startStatus = ""
    @Published var saver: GameActions.MemorySaver?         // 开启省内存模式 (tools/builder_jobs/memory_saver.py)
    @Published var diagnostics: GameActions.MemorySaver?   // 诊断模式 (the same module, its 'diagnostics' switch)
    @Published var saverNote = ""
    private(set) var loaded = false   // the switches were read once
    private var loading: Task<Void, Never>?

    /// Share an in-flight read so the case copies see the switches at the same time.
    func loadSwitches(_ app: String) async {
        if let loading { await loading.value; return }
        let task = Task { @MainActor in
            do {
                saver = try await TabClient.decode(GameActions.MemorySaver.self, "storage", "memory_saver", app: app)
                diagnostics = try await TabClient.decode(GameActions.MemorySaver.self, "storage", "diagnostics", app: app)
                saverNote = ""
            } catch { saverNote = error.localizedDescription }
            loaded = true
        }
        loading = task
        await task.value
        loading = nil
    }

    /// The switches of these apps, read one after the other in the background (the home page, once the list is there,
    /// and the case that comes to the middle), so every case opens with its buttons where they stay.
    static func preload(_ apps: [String]) async {
        for app in apps where !of(app).loaded {
            await of(app).loadSwitches(app)
        }
    }
}

/// A built game's actions, on its case's back (scheme A): start, the switches, its update, and the
/// buttons of its pages, which open under the Cover Flow (`section`).
struct GameActions: View {
    @EnvironmentObject var model: Model
    let app: InstalledReport.App
    @Binding var section: String?   // the game page open under the Cover Flow (T.gamePages), none at first
    /// The back laid on top, which takes clicks and Return; the Cover Flow's drawn copies only show the same state.
    let live: Bool
    let started: () -> Void   // the game is being started: its case grows over the stage (CoverFlow.launches)
    @ObservedObject private var state: GameCardState
    @ObservedObject private var gameLaunch = GameLaunchState.shared
    private let launchKey: GameLaunchState.Key

    /// Laid out for the case opened over the stage (CaseDetail): the game's name and platforms on top, larger type and
    /// controls, the pages in one row; on the case's back (false) small, in one narrow column.
    let wide: Bool
    static let column: CGFloat = 300

    init(app: InstalledReport.App, section: Binding<String?>, live: Bool, wide: Bool = false, started: @escaping () -> Void = {}) {
        self.app = app
        self._section = section
        self.live = live
        self.wide = wide
        self.started = started
        self._state = ObservedObject(wrappedValue: GameCardState.of(app.app))
        self.launchKey = GameLaunchState.Key(url: URL(fileURLWithPath: app.app))
    }

    private var gpu: String { get { state.gpu } nonmutating set { state.gpu = newValue } }
    private var updatingThisGame: Bool { model.jobRunning && model.updating == app.app }
    private var startStatus: String { get { state.startStatus } nonmutating set { state.startStatus = newValue } }
    private var saver: MemorySaver? { get { state.saver } nonmutating set { state.saver = newValue } }
    private var diagnostics: MemorySaver? { get { state.diagnostics } nonmutating set { state.diagnostics = newValue } }
    private var saverNote: String { get { state.saverNote } nonmutating set { state.saverNote = newValue } }

    /// A card switch's state (memory_saver.py state): the game reads its file at its next start.
    struct MemorySaver: Decodable { let available: Bool; let on: Bool; let file: String; let unknown_word: String? }

    /// The switches, as the game will read them at its next start (their files next to its controls.txt): normally read
    /// before the case opens (GameCardState.preload); read now if not yet. The opened case reads them again once its
    /// opening animation is over (a switch may have changed elsewhere): no process during the animation, nothing moves.
    private func loadSaver() async {
        if !state.loaded { await state.loadSwitches(app.app); return }
        guard live else { return }
        try? await Task.sleep(for: .milliseconds(800))
        guard !Task.isCancelled else { return }
        await state.loadSwitches(app.app)
    }
    private func setSaver(_ on: Bool) {
        Task {
            do {
                saver = try await TabClient.decode(MemorySaver.self, "storage", "set_memory_saver", app: app.app, args: ["on": on])
                saverNote = T.memorySaverNext
            } catch { saverNote = error.localizedDescription; await loadSaver() }
        }
    }
    private func setDiagnostics(_ on: Bool) {
        Task {
            do {
                diagnostics = try await TabClient.decode(MemorySaver.self, "storage", "set_diagnostics", app: app.app, args: ["on": on])
                saverNote = T.memorySaverNext
            } catch { saverNote = error.localizedDescription; await loadSaver() }
        }
    }

    /// Tears of the Kingdom and Breath of the Wild start through the Settings page's Play (tab_settings.play): the choices
    /// only Play passes (the 16x ground) go with it, and interpolation waits for the GPU check. The others open as apps.
    private var startsWithSettings: Bool { Model.pages(app.game).contains("settings") }

    private var startButton: some View {
        Button(action: start) {
            Label(gameLaunch.running.contains(launchKey) ? T.gameRunning : T.startGame, systemImage: "play.fill")
                .font((wide ? Font.title3 : .callout).weight(.semibold))
                .frame(maxWidth: .infinity).padding(.vertical, wide ? 4 : 0)
        }
        .frame(maxWidth: wide ? Self.column : .infinity)
        .buttonStyle(.borderedProminent).tint(.green).controlSize(.large)
        .disabled(gameLaunch.isBusy(launchKey) || updatingThisGame)
        .keyboardShortcut(live ? KeyboardShortcut.defaultAction : nil)
    }

    var body: some View {
        Group {
            if wide {   // the opened case: its details from the top, the start in the bottom-right corner
                VStack(alignment: .trailing, spacing: 8) {
                    ScrollView(.vertical, showsIndicators: false) { details }
                    if !startStatus.isEmpty { Text(startStatus).font(.caption).foregroundStyle(.secondary) }
                    startButton
                }
            } else {    // a case's back is small (232 x 375 before its 8%): one column, scrolling if a reason is long
                ScrollView(.vertical, showsIndicators: false) { details }
            }
        }
        .task {
            // read once, after the opening animation (a Python process; only the start uses it)
            guard live, startsWithSettings, gpu == "checking" else { return }
            try? await Task.sleep(for: .milliseconds(800))
            guard !Task.isCancelled else { return }
            struct Probe: Decodable { let gpu: String }
            gpu = (try? await TabClient.decode(Probe.self, "settings", "probe", app: app.app).gpu) ?? "unknown"
        }
        .task(id: app.app) { await loadSaver() }   // the backend says which games have the switch (memory_saver.GAMES)
    }

    private var details: some View {
            VStack(alignment: .leading, spacing: wide ? 12 : 7) {
                if wide {   // the opened case: the game's name and platforms over its actions
                    VStack(alignment: .leading, spacing: 6) {
                        Text(T.gameName(app.game ?? "")).font(.title.weight(.bold)).padding(.trailing, 40)
                        HStack(spacing: 6) {
                            ForEach(T.gamePlatforms(app.game ?? "").components(separatedBy: " · "), id: \.self) { p in
                                Text(p).font(.caption).foregroundStyle(.secondary)
                                    .padding(.horizontal, 8).padding(.vertical, 2).background(.white.opacity(0.1), in: Capsule())
                            }
                        }
                    }
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text("\(app.name) \(T.version(app.version))").font((wide ? Font.callout : .caption).weight(.semibold)).lineLimit(2)
                        .help(app.app)   // where the app is
                    Text(T.kind(app.kind)).font((wide ? Font.callout : .caption2).weight(.semibold))
                        .foregroundStyle(app.kind == "express" || app.kind == "fast" ? .green : .secondary)
                    if app.kind != "express" { Text(app.reason).font(wide ? .caption : .caption2).foregroundStyle(.secondary).lineLimit(4) }
                }
                if !wide {   // the start, first on the narrow back (opened: the bottom-right corner, body)
                    startButton
                    if !startStatus.isEmpty { Text(startStatus).font(.caption2).foregroundStyle(.secondary) }
                }
                if let saver, saver.available {
                    Toggle(T.memorySaver, isOn: Binding(get: { saver.on }, set: { setSaver($0) }))
                        .help(T.memorySaverHelp)
                    if let w = saver.unknown_word { Text(T.memorySaverUnknown(w)).font(.caption2).foregroundStyle(.orange) }
                }
                // Let release users turn off diagnostics enabled by an earlier Launcher.
                if let diagnostics, diagnostics.available, !Paths.isRelease || diagnostics.on {
                    Toggle(T.diagnostics, isOn: Binding(get: { diagnostics.on }, set: { setDiagnostics($0) }))
                        .help(T.diagnosticsHelp)
                }
                if !saverNote.isEmpty { Text(saverNote).font(.caption2).foregroundStyle(.secondary) }
                let busy = model.jobRunning
                switch app.kind {
                case "express", "fast":
                    Button { model.update(app) } label: { Text(T.updateButton(app.kind)).frame(maxWidth: .infinity) }
                        .buttonStyle(.borderedProminent).disabled(busy)
                case "full":
                    Button { if let game = app.game { model.buildGame(game) } } label: { Text(T.updateButton(app.kind)).frame(maxWidth: .infinity) }
                        .buttonStyle(.borderedProminent).disabled(busy)
                default:
                    EmptyView()
                }
                if app.shaders == "title" {
                    Button { model.updateShaders(app) } label: { Text(T.fillShaders).frame(maxWidth: .infinity) }
                        .buttonStyle(.borderedProminent).disabled(busy)
                    Text(T.quickApp).font(.caption2).foregroundStyle(.secondary)
                }
                if model.pageApps.contains(where: { $0.app == app.app }) {
                    LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 5), count: 3), spacing: wide ? 8 : 5) {
                        ForEach(T.gamePages.filter { Model.pages(app.game).contains($0.0) }, id: \.0) { id, label in
                            Button { section = section == id ? nil : id } label: { Text(label).frame(maxWidth: .infinity) }
                                .buttonStyle(.bordered).tint(section == id ? .accentColor : nil)
                        }
                        if Model.quickGames.contains(app.game ?? "") {
                            Button { model.quickStart(app) } label: { Text(T.quickStart).frame(maxWidth: .infinity) }
                                .buttonStyle(.bordered).help(T.quickStartHelp)
                                .disabled(busy)
                        }
                    }
                }
            }
            .controlSize(wide ? .regular : .small)
            .frame(maxWidth: wide ? Self.column : .infinity, alignment: .leading)   // one column, every button as wide
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func start() {
        guard !updatingThisGame, gameLaunch.begin(launchKey) else { return }
        startStatus = T.starting
        started()
        struct Played: Decodable { let ok: Bool; let reason: String; let detail: String; let held: [String] }
        Task {
            var opened = false
            do {
                if startsWithSettings {
                    let r = try await TabClient.decode(Played.self, "settings", "play", app: app.app, args: ["gpu": gpu])
                    opened = r.ok
                    startStatus = r.ok ? (r.held.isEmpty ? "" : T.startedWithout(r.held))
                                       : [r.reason, r.detail].filter { !$0.isEmpty }.joined(separator: " ")
                } else {
                    _ = try await NSWorkspace.shared.openApplication(at: URL(fileURLWithPath: app.app), configuration: .init())
                    opened = true
                    startStatus = ""
                }
            } catch {
                startStatus = error.localizedDescription
            }
            await gameLaunch.finish(launchKey, opened: opened)
        }
    }
}

/// The back of a game not built yet (scheme A): the Build page's three steps, and the button that opens it.
private struct EmptyBack: View {
    let ready: Bool          // the installed apps were scanned: the game is known to be missing
    let live: Bool           // the back on top: Return adds the game
    var wide = false         // the case opened over the stage: its name on top, larger type (GameActions.wide)
    var name = ""
    let add: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: wide ? 14 : 8) {
            if wide { Text(name).font(.title.weight(.bold)).padding(.trailing, 40) }
            Text(T.notBuiltYet).font((wide ? Font.body : .caption).weight(.semibold))
            ForEach(Array([T.page1, T.page2, T.page3].enumerated()), id: \.offset) { n, step in
                Label { Text(step).font(wide ? .body : .caption) } icon: { Image(systemName: "\(n + 1).circle.fill").foregroundStyle(.secondary) }
            }
            Button(action: add) { Label(T.addGame, systemImage: "plus").font((wide ? Font.title3 : .callout).weight(.semibold)).frame(maxWidth: wide ? 200 : .infinity) }
                .buttonStyle(.borderedProminent).controlSize(.large).padding(.top, 4)
                .disabled(!ready)
                .keyboardShortcut(live ? KeyboardShortcut.defaultAction : nil)
        }
    }
}

/// One of a built game's pages, shown under its buttons; each asks tools/builder_jobs about this app.
struct GamePage: View {
    let id: String
    let app: String

    var body: some View {
        switch id {
        case "settings": SettingsPage(app: app)
        case "mods": ModsPage(app: app)
        case "controls": ControlsPage(app: app)
        case "storage": StoragePage(app: app)
        default: SavesPage(app: app)
        }
    }
}
