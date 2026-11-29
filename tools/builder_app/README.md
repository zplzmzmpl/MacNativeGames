# MNG Launcher · macOS

本目录维护《时之笛》桌面版 Launcher 的 SwiftUI 源码。界面通过 `tools/builder_jobs` 调用游戏打包与更新逻辑。

源码基于上游迁移 Launcher 仓库前的最后一版公开实现，按本 fork 的《时之笛》后端适配。 [上游源码 `61b95acc`](https://github.com/ly05010419/MacNativeGames/tree/61b95acc79eb464742c86a4cb7239622c1cb533a/tools/builder_app)

完整 App 的构建和签名步骤见[仓库 README](../../README.md#构建本机版-launcher)。Swift 包没有第三方依赖，完整 App 复用现有 Launcher 内的 Python、离线依赖、更新脚本和界面资源。
