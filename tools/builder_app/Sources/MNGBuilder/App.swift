import AppKit
import SwiftUI

@main
struct BuilderApp: App {
    @NSApplicationDelegateAdaptor(Delegate.self) var delegate
    @StateObject private var model = Model()

    var body: some Scene {
        Window(T.title, id: "main") {
            ContentView()
                .frame(minWidth: 640, minHeight: 620)
                .overlay(alignment: .bottomTrailing) { VersionLabel() }
                .sheet(item: $model.launcherNotesPanel) { panel in
                    WhatsNewSheet(panel: panel)
                }
                .task {
                    if let notes = model.installedLauncherNotes,
                       notes.version != UserDefaults.standard.string(forKey: LauncherReleaseNotes.acknowledgedVersionKey),
                       model.launcherNotesPanel == nil {
                        model.launcherNotesPanel = .installed(notes)
                    }
                }
                .environmentObject(model)   // after the overlay: the version label reads the model too
        }
        .windowResizability(.contentMinSize)
        Settings { UsageStatsSettings() }   // MNG Launcher > Settings… (UsageStats.swift)
    }
}

/// The Launcher's version and bundled source commit from Info.plist.
struct VersionLabel: View {
    @EnvironmentObject var model: Model
    private let info = Bundle.main.infoDictionary ?? [:]

    var body: some View {
        let version = info["CFBundleShortVersionString"] as? String ?? "?"
        let commit = (info["MNGSourceCommit"] as? String).map { String($0.prefix(8)) } ?? "?"
        Group {
            if let notes = model.installedLauncherNotes {
                Button {
                    model.launcherNotesPanel = .installed(notes)
                } label: {
                    versionBadge(T.version(version))
                }
                .buttonStyle(.plain)
                .help("\(T.whatsNew) · \(T.versionHelp(commit))")
            } else {
                versionBadge(Paths.isRelease ? T.version(version) : T.devVersion(commit))
                    .help(T.versionHelp(commit))
            }
        }
        .padding(8)
        .accessibilityIdentifier("launcher-version")
    }

    private func versionBadge(_ text: String) -> some View {
        Text(text)
            .font(.caption2.monospacedDigit()).foregroundStyle(.secondary)
            .padding(.horizontal, 6).padding(.vertical, 2)
            .background(.regularMaterial, in: Capsule())
            .contentShape(Capsule())
    }
}

extension Notification.Name {
    static let mngOpenFiles = Notification.Name("MNGOpenFiles")
}

final class Delegate: NSObject, NSApplicationDelegate {
    /// Files opened before the window's model exists (open -a "MNG Launcher" <files> starts the app with them).
    static var pending: [URL] = []

    func application(_ application: NSApplication, open urls: [URL]) {
        Delegate.pending += urls
        NotificationCenter.default.post(name: .mngOpenFiles, object: urls)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        // dark always, whatever the Mac's own setting (user 2026-11-19: "默认 改成 黑色背景 不用 白色背景"): the window,
        // Settings and the alerts alike
        NSApp.appearance = NSAppearance(named: .darkAqua)
        NSApp.setActivationPolicy(.regular)   // a bare executable (swift run) gets a Dock icon and focus too
        NSApp.activate(ignoringOtherApps: true)
        UsageStats.start()   // the day's report of active players, unless turned off (UsageStats.swift)
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
