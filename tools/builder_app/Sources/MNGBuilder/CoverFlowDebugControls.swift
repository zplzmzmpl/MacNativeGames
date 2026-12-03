import SwiftUI

struct CoverFlowDebugControls: View {
    @Binding var depthLayers: Bool
    @Binding var depthReach: Double
    @Binding var slowMotion: Int

    private let depthReaches = [0.05, 0.10, 0.15]
    private let slowMotions = [1, 2, 3, 5, 10, 20, 50]

    var body: some View {
        HStack(spacing: 8) {
            capsule {
                Toggle(T.depthLayers, isOn: $depthLayers)
                    .toggleStyle(.switch)
                    .controlSize(.small)
            }
            capsule {
                Menu {
                    Picker(T.depthReach, selection: $depthReach) {
                        ForEach(depthReaches, id: \.self) { reach in
                            Text(String(format: "%.2f", reach)).tag(reach)
                        }
                    }
                    .pickerStyle(.inline)
                } label: {
                    Label("\(T.depthReach) \(String(format: "%.2f", depthReach))", systemImage: "cube.transparent")
                }
                .menuStyle(.borderlessButton)
                .fixedSize()
            }
            capsule {
                Menu {
                    Picker(T.slowMotion, selection: $slowMotion) {
                        ForEach(slowMotions, id: \.self) { factor in
                            Text(T.slowMotionTimes(factor)).tag(factor)
                        }
                    }
                    .pickerStyle(.inline)
                } label: {
                    Label(slowMotion == 1 ? T.slowMotion : "\(T.slowMotion) ×\(slowMotion)", systemImage: "tortoise")
                }
                .menuStyle(.borderlessButton)
                .fixedSize()
            }
        }
    }

    private func capsule<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        content()
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(.black.opacity(0.45), in: Capsule())
            .foregroundStyle(.white)
            .environment(\.colorScheme, .dark)
    }
}
