import Foundation

struct LauncherReleaseNotes: Decodable {
    static let acknowledgedVersionKey = "launcher.whatsNewAcknowledgedVersion"

    struct Item: Decodable {
        let zh: String
        let en: String

        var hasTranslations: Bool {
            !zh.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            !en.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
    }

    let version: String
    let items: [Item]

    static func installed(in bundle: Bundle) -> Self? {
        guard let version = bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String,
              let url = bundle.url(forResource: "whats-new", withExtension: "json"),
              let data = try? Data(contentsOf: url),
              let notes = try? JSONDecoder().decode(Self.self, from: data),
              notes.version == version, !notes.items.isEmpty,
              notes.items.allSatisfy(\.hasTranslations) else { return nil }
        return notes
    }
}

struct LauncherRelease: Decodable {
    private enum CodingKeys: String, CodingKey { case version, url, notes }

    let version: String
    let url: URL
    let notes: [LauncherReleaseNotes.Item]

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        version = try values.decode(String.self, forKey: .version)
        url = try values.decode(URL.self, forKey: .url)
        // A missing or malformed notes file does not prevent an otherwise valid update.
        notes = (try? values.decode([LauncherReleaseNotes.Item].self, forKey: .notes))?
            .filter(\.hasTranslations) ?? []
    }
}
