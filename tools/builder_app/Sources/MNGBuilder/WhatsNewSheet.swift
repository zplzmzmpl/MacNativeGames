import AppKit
import SwiftUI

enum LauncherNotesPanel: Identifiable {
    case installed(LauncherReleaseNotes)
    case available(LauncherRelease)

    var id: String {
        switch self {
        case .installed(let notes): return "installed-\(notes.version)"
        case .available(let release): return "available-\(release.version)"
        }
    }

    var version: String {
        switch self {
        case .installed(let notes): return notes.version
        case .available(let release): return release.version
        }
    }

    var items: [LauncherReleaseNotes.Item] {
        switch self {
        case .installed(let notes): return notes.items
        case .available(let release): return release.notes
        }
    }
}

struct WhatsNewSheet: View {
    @EnvironmentObject private var model: Model
    @Environment(\.dismiss) private var dismiss
    let panel: LauncherNotesPanel

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            VStack(alignment: .leading, spacing: 4) {
                Text(T.whatsNew).font(.title2.weight(.semibold)).accessibilityAddTraits(.isHeader)
                Text(T.version(panel.version)).foregroundStyle(.secondary)
            }
            if panel.items.isEmpty {
                Text(T.notesUnavailable).foregroundStyle(.secondary)
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 9) {
                        ForEach(Array(panel.items.enumerated()), id: \.offset) { _, item in
                            HStack(alignment: .firstTextBaseline, spacing: 9) {
                                Text("•").accessibilityHidden(true)
                                Text(T.zh ? item.zh : item.en).fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .textSelection(.enabled)
                }
                .frame(maxHeight: 280)
            }
            HStack {
                if case .available(let release) = panel {
                    Button(T.updateManual) { NSWorkspace.shared.open(release.url) }.buttonStyle(.link)
                }
                Spacer()
                Button(T.closeWhatsNew, action: close).keyboardShortcut(.cancelAction)
                    .accessibilityIdentifier("launcher-notes-close")
                if case .available(let release) = panel {
                    Button(T.updateTo(release.version)) {
                        dismiss()
                        model.updateLauncher()
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(model.launcherUpdateBlocked || model.launcherUpdateRunning)
                    .help(model.launcherUpdateBlocked ? T.updateBlocked : T.updateHelp)
                }
            }
        }
        .padding(24)
        .frame(width: 500)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("launcher-whats-new")
    }

    private func close() {
        if case .installed(let notes) = panel {
            UserDefaults.standard.set(notes.version, forKey: LauncherReleaseNotes.acknowledgedVersionKey)
        }
        dismiss()
    }
}
