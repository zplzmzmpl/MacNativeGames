import Foundation
import Testing
@testable import MNGBuilder

struct UpdateCardTests {
    private func app(_ kind: String, shaders: String = "full") -> InstalledReport.App {
        InstalledReport.App(app: "/OOT.app", name: "OOT", game: "oot", version: "131072",
                            kind: kind, reason: "original reason", work: "/work", commit: nil, shaders: shaders)
    }

    @Test func inPlaceUpdatesShareOneActionAndOnlyFastWarnsAboutShaders() {
        let express = app("express").updateCard
        let fast = app("fast").updateCard
        #expect(express.action == .update)
        #expect(fast.action == .update)
        #expect(T.updateGame == T.s("Update", "更新"))
        #expect(express.status == fast.status)
        #expect(express.detail == nil)
        #expect(fast.detail == T.rebuildShaders)
        #expect(T.rebuildShaders.contains(T.s("shaders again", "重新准备着色器")))
        #expect(T.rebuildShaders.contains(T.s("longer", "可能较慢")))
        #expect(T.rebuildShaders.contains(T.s("don’t need to import", "无需重新导入")))
        #expect(T.jobTitle("express") == T.jobTitle("fast"))
    }

    @Test func fullBuildAndUnavailablePlansPreserveTheirReasons() {
        let full = app("full").updateCard
        #expect(full.action == .fullBuild)
        #expect(full.detail == "original reason")
        #expect(T.fullBuild == T.s("Full build", "完整打包"))
        #expect(app("current").updateCard.status == T.upToDate)
        for kind in ["current", "error", "unknown"] {
            let card = app(kind).updateCard
            #expect(card.action == nil)
            #expect(card.detail == "original reason")
        }
    }

    @Test func fillingShadersIsSeparateFromTheUpdatePlan() {
        let quick = app("current", shaders: "title")
        #expect(quick.updateCard.action == nil)
        #expect(quick.offersShaderCompletion)
        #expect(app("fast", shaders: "title").offersShaderCompletion)
        #expect(!app("fast").offersShaderCompletion)
        #expect(!app("full").offersShaderCompletion)
        #expect(T.jobTitle("shaders") != T.jobTitle("fast"))
        #expect(T.fillShaders == T.s("Fill in shaders", "补全着色器"))
    }
}
