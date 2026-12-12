// swift-tools-version:6.0
// The macOS window used by the local Launcher build in the repository README.
import PackageDescription

let package = Package(
    name: "MNGBuilder",
    platforms: [.macOS("26.0")],
    targets: [
        .executableTarget(name: "MNGBuilder", path: "Sources/MNGBuilder"),
        .testTarget(name: "MNGBuilderTests", dependencies: ["MNGBuilder"]),
    ],
    swiftLanguageModes: [.v5]
)
