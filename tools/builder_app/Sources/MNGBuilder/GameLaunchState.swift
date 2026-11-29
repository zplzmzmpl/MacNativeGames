import AppKit
import Combine

@MainActor
final class GameLaunchState: ObservableObject {
    enum Key: Hashable {
        case bundle(String)
        case path(String)

        init(url: URL) {
            if let identifier = Bundle(url: url)?.bundleIdentifier {
                self = .bundle(identifier)
            } else {
                self = .path(url.standardizedFileURL.resolvingSymlinksInPath().path)
            }
        }
    }

    static let shared = GameLaunchState()

    @Published private(set) var running: Set<Key> = []
    @Published private(set) var launching: Set<Key> = []
    private let workspace: NSWorkspace
    private var observation: NSKeyValueObservation?

    init(workspace: NSWorkspace = .shared) {
        self.workspace = workspace
        refresh()
        observation = workspace.observe(\.runningApplications, options: [.new]) { [weak self] _, _ in
            Task { @MainActor in self?.refresh() }
        }
    }

    func isBusy(_ key: Key) -> Bool {
        launching.contains(key) || running.contains(key)
    }

    func begin(_ key: Key) -> Bool {
        refresh()
        guard !isBusy(key) else { return false }
        launching.insert(key)
        return true
    }

    func finish(_ key: Key, opened: Bool) async {
        // A successful open request can finish before Launch Services publishes the new process.
        if opened {
            let clock = ContinuousClock()
            let deadline = clock.now + .seconds(2)
            refresh()
            while !running.contains(key), clock.now < deadline, !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(100))
                refresh()
            }
        }
        launching.remove(key)
    }

    private func refresh() {
        var current: Set<Key> = []
        for app in workspace.runningApplications where !app.isTerminated {
            if let identifier = app.bundleIdentifier {
                current.insert(.bundle(identifier))
            }
            if let url = app.bundleURL {
                current.insert(.path(url.standardizedFileURL.resolvingSymlinksInPath().path))
            }
        }
        if current != running {
            running = current
        }
    }
}
