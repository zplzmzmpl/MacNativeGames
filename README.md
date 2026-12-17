# 时之笛 · MacNativeGames

这个 fork 维护 **Switch 2 版《塞尔达传说 时之笛》** 的 Apple Silicon macOS 移植。支持的游戏更新为 **v131072**。本 fork 面向键盘和鼠标玩家，维护 macOS 桌面版。运行和打包使用你自己导出的游戏，仓库保留《时之笛》构建所需的上游共享源码。

游戏源码在 `games/oot`。上游共用的 NVN 图形后端和部分工具仍在 `games/totk`，沿用原路径以便同步。

## Activities
![Alt](https://repobeats.axiom.co/api/embed/175d86a37f04c7e04e2b42afccf79952ea8f8cfe.svg "Repobeats analytics image")

## 与上游的差异

下表以 2026-12-10 的上游源码为基准。两边的《时之笛》桌面版都支持 v131072，均可从玩家自己的游戏导出打包。 [上游源码 `2bc7c2d0`](https://github.com/ly05010419/MacNativeGames/tree/2bc7c2d0446a720abd2172ede6eb61dbe505209a)

| 项目 | 本 fork | 上游 |
| --- | --- | --- |
| 维护范围 | 专注 Apple Silicon macOS 桌面版《时之笛》，Launcher 只有这一款游戏。 | 多游戏项目，部分游戏也有 iPhone 和 iPad 构建。 |
| Launcher | 仓库内维护《时之笛》专用的 SwiftUI 界面，可用现有 Launcher 作模板在本机重打包。更新或补全着色器后留在游戏卡片，玩家自行启动。 | 提供多游戏 Launcher 和签名、公证的正式发行版。由 Launcher 发起的打包任务完成后会自动打开游戏。 |
| 着色器和管线 | ShaderData 的种子和 Metal 库分片按文件名、内容摘要和布局独立复用。运行时、管线清单和本机环境均匹配且签名通过时，更新可整包复用 Metal 管线。需要更新时只替换变化的归档。 | 提供极速更新、快速更新和完整打包，也复用工作目录中的着色器与管线缓存。 |
| 外接卷与内嵌数据 | 内嵌 GameData 与工作目录的签名数据包匹配时，优先在游戏 App 所在的 APFS 卷上克隆，避免重新从外接工作卷复制整份 RomFS。 | 支持内嵌或独立存储。内嵌时，从工作目录复制签名数据包，同在一个 APFS 卷时可以克隆。 |
| 封面和图标 | Launcher 卡片与 macOS 游戏图标使用仓库中的 `local-assets/covers/oot.jpg`。图标在构建 Launcher 时预先生成。 | Launcher 封面从 GameTDB 下载，游戏 App 图标在各游戏的打包流程中生成。 |
| Launcher 打包 | 运行时构建输入一致且产物通过 SHA-256 和签名校验时，复用上一版的运行时和配套工具。新 manifest 绑定当前源码提交。 | 在发布源码快照中重新构建预编译程序，并在 manifest 中绑定源码提交和二进制哈希。 |

历次同步、fork 改动和验证结果见[更新记录](CHANGELOG.md)。

## 安装与更新

- 使用 Apple Silicon Mac 和 macOS 26 或更新版本。首次打包需要完整 Xcode 和 Metal Toolchain。
- 在 **MNG Launcher** 中选择《时之笛》。首次打包或 Launcher 要求完整打包时，导入自己的 v131072 游戏导出。
- 已安装的游戏从 Launcher 卡片更新。Launcher 使用它随附的源代码和着色器清单。要应用本仓库的新提交，先安装包含这些改动的 Launcher 构建。

更新前退出游戏。工作目录在外接卷上时，先挂载该卷，再在游戏卡片的「存储」确认工作目录。按卡片提示操作。

| 卡片显示 | 操作 |
| --- | --- |
| **更新** | 无需重新导入游戏文件。Launcher 会复用工作目录里的游戏数据和仍匹配的着色器，按随附清单更新运行时、着色器和管线。若卡片提示需要重新准备着色器，更新可能较慢。 |
| **完整打包** | 按提示导入自己的 v131072 游戏导出，沿用现有 App 位置和工作目录。 |
| **已是最新** | 已装的游戏与 Launcher 随附的源码和清单匹配，可以直接启动。 |

更新完成后点「启动游戏」，确认能进入标题并读取原存档。打包或更新失败时，Launcher 会显示失败原因和可用的步骤日志尾部。「打开日志」会优先打开错误指向的步骤日志，也可在工作目录的 `logs/` 下查找。解决后沿用同一工作目录重试。

「更新」由 Launcher 自动选择复用着色器（`express`）或从工作目录重新准备（`fast`，对应 `--seed`）。快速版另有「补全着色器」，可以把仅带标题画面等启动着色器的 App 补成完整版。更改代码模组后，需要在打包页完整打包才能应用更改。

在 `~/Library/Logs/MacNativeGames/builder-app-oot-*.log` 查看更新耗时。时间字段以秒为单位。

- `shader resources checked` 包括清单、上下文、仓库与工作目录两份翻译器的 SHA-256，以及文件校验。`warm-up lists resolved` 单独计时。
- `shader seed verification` 和 `Metal library verification` 分别记录文件身份检查次数和耗时（`stat`、`stat_s`）、命中数（`hits`）、回退哈希（`fallback_sha256`、`hash_s`）及验证记录读写（`read_s`、`writes`、`write_s`）。
- `ctime_only` 是回退哈希中仅状态变更时间有变化的文件数。后台删除旧种子的硬链接也可能造成这种变化。打包仍会重新核对这些文件的 SHA-256。

ShaderData 种子和 Metal 库分片的复用数、重写数及耗时也分别记入日志。仅预热清单或构建元数据变化时，两组分片都可复用。需要更新的 ShaderData 包先在临时目录签名并通过严格校验，再发布到工作目录。

Metal 编译选项相同时，升级编译器会保留通过源文件和库校验的产物，只补编缺失或损坏的库。所用编译器记录在库目录的 `compiler.txt`，仅版本变化可沿用 ShaderData 签名。

macOS 版本或构建号变化后，GPU 和归档格式匹配的管线存档会交给 Metal 核对。命中的管线继续使用，缺失或校验失败的管线重新编译。工作目录的 `logs/compute-pipelines.log` 记录旧条目中交给 Metal 检查描述符的数量（`archive_checked`）、命中数（`archive_hits`）和未检查描述符的数量（`archive_unavailable`），同一条目只统计首次处理。

[中文安装和排错文档](games/oot/docs/install.zh-CN.md) · [游戏功能与设置](games/oot/README.md) · [构建本机 Launcher](#构建本机版-launcher)

## 构建本机版 Launcher

本 fork 的 SwiftUI 界面源码在 [`tools/builder_app`](tools/builder_app)。要更新本机版，准备一个可运行的 `/Applications/MNG Launcher.app` 作为资源模板。构建会编译 Launcher 界面，并复用模板的 Python、离线依赖和界面资源。上一版的运行时和配套工具仅在构建输入、二进制 SHA-256 和签名校验均通过时复用。首次使用这套流程时会重编一次，为下一版生成构建输入指纹。需要 Apple Silicon、完整 Xcode、`uv` 和 Python 3.14。构建从 Git 提交取源码，请先提交要打包的改动。

在仓库根目录执行以下命令。所有构建文件都放在同一个临时目录中。

本机版统一用仓库中的 `local-assets/covers/oot.jpg` 作为《时之笛》的 Launcher 封面和 macOS 游戏图标。构建 Launcher 时会保留原图，并把它预先转换为随包携带的 `.icns`。以后打包或更新游戏时直接使用该图标。

```sh
output=$(mktemp -d "$PWD/.launcher-build.XXXXXX")
commit=$(git rev-parse HEAD)
app="$output/MNG Launcher.app"
template="/Applications/MNG Launcher.app"
mkdir "$output/source" "$output/temp" "$output/offline" "$output/previous"
export TMPDIR="$output/temp" UV_CACHE_DIR="$output/uv-cache"
export MNG_DEPS_CACHE="$output/deps-cache" PYTHONDONTWRITEBYTECODE=1
uv venv --python 3.14 "$output/.venv"
ditto "$template" "$app"
resources="$app/Contents/Resources"
info="$app/Contents/Info.plist"

if codesign --verify --strict "$template" &&
  previous_commit=$(/usr/libexec/PlistBuddy -c 'Print MNGSourceCommit' "$info") &&
  previous_sha=$(/usr/libexec/PlistBuddy -c 'Print MNGSourceArchiveSHA256' "$info") &&
  printf '%s  %s\n' "$previous_sha" "$resources/source.tar.gz" | shasum -a 256 -c - &&
  tar -xzf "$resources/source.tar.gz" -C "$output/previous" .prebuilt; then
  printf '%s\n' "$previous_commit" > "$output/previous/.mng-source-commit"
fi

uv run --python "$output/.venv/bin/python" python -B tools/launcher_source.py \
  pathspecs "$commit" > "$output/pathspecs"
archive_specs=()
while IFS= read -r spec; do archive_specs+=("$spec"); done < "$output/pathspecs"
git archive "$commit" -- "${archive_specs[@]}" | tar -xf - -C "$output/source"
printf '%s\n' "$commit" > "$output/source/.mng-source-commit"

xcrun swift build -c release --package-path "$output/source/tools/builder_app" \
  --scratch-path "$output/swift" --cache-path "$output/swift-cache" \
  --config-path "$output/swift-config" --security-path "$output/swift-security" \
  -Xswiftc -module-cache-path -Xswiftc "$output/swift-modules"
launcher_exec=$(/usr/libexec/PlistBuddy -c 'Print CFBundleExecutable' "$info")
cp "$output/swift/release/MNGBuilder" "$app/Contents/MacOS/$launcher_exec"
for dependency in SwiftTerm swift-argument-parser; do
  notices="$resources/licenses/$dependency"
  if [ -d "$notices" ]; then find -P "$notices" -depth -delete; fi
done
for name in covers.json Covers Depth SharpScenes; do
  asset="$resources/$name"
  if [ -e "$asset" ] || [ -L "$asset" ]; then find -P "$asset" -depth -delete; fi
done
if [ -f "$output/source/local-assets/covers/oot.jpg" ]; then
  mkdir -p "$resources/LocalCovers"
  cp "$output/source/local-assets/covers/oot.jpg" "$resources/LocalCovers/oot.jpg"
fi
if [ -f "$resources/LocalCovers/oot.jpg" ]; then
  uv run --offline --python "$output/.venv/bin/python" python -B \
    "$output/source/games/oot/scripts/extract_app_icon.py" \
    --cover "$resources/LocalCovers/oot.jpg" --output "$output/source/local-assets/covers/oot.icns"
fi

offline_sha=$(/usr/libexec/PlistBuddy -c 'Print MNGOfflineStoreSHA256' "$info")
printf '%s  %s\n' "$offline_sha" "$resources/offline.tar" | shasum -a 256 -c -
tar -xf "$resources/offline.tar" -C "$output/offline"
uv run --offline --python "$output/.venv/bin/python" python -B - "$output/offline/offline" <<'PY'
import json
from pathlib import Path
import sys

store = Path(sys.argv[1])
manifest = store / 'manifest.json'
data = json.loads(manifest.read_text())
icons = [digest for digest, name in data['files'].items() if name.endswith(' app icon')]
if icons:
    for digest in icons:
        (store / 'files' / digest).unlink(missing_ok=True)
        del data['files'][digest]
    manifest.write_text(json.dumps(data, indent=2) + '\n')
    (store / '.checked.json').unlink(missing_ok=True)
PY
tar --disable-copyfile -cf "$resources/offline.tar" -C "$output/offline" offline
(
  cd "$output/source"
  MNG_OFFLINE_STORE="$output/offline/offline" uv run --offline \
    --python "$output/.venv/bin/python" python -B tools/prebuilt.py build "$output/source" \
    --reuse-from "$output/previous"
)
tar --disable-copyfile --exclude='./.mng-source-commit' \
  -czf "$resources/source.tar.gz" -C "$output/source" .
```

同版本重打包时沿用模板的版本号。需要升版时修改 `version`。签名前按[更新记录](CHANGELOG.md)编辑 `$resources/whats-new.json` 中的版本和说明。

```sh
version=$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$info")
source_sha=$(shasum -a 256 "$resources/source.tar.gz" | awk '{print $1}')
offline_sha=$(shasum -a 256 "$resources/offline.tar" | awk '{print $1}')
plutil -replace CFBundleVersion -string "$version" "$info"
plutil -replace CFBundleShortVersionString -string "$version" "$info"
plutil -replace CFBundleDevelopmentRegion -string en "$info"
plutil -replace CFBundleLocalizations -json '["en","zh-Hans"]' "$info"
plutil -replace MNGLauncherCommit -string "$commit" "$info"
plutil -replace MNGSourceCommit -string "$commit" "$info"
plutil -replace MNGSourceArchiveSHA256 -string "$source_sha" "$info"
plutil -replace MNGOfflineStoreSHA256 -string "$offline_sha" "$info"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
```

签名验证通过后，退出 Launcher，备份旧版，再把临时目录里的 App 放进 `/Applications`。用 macOS 的临时目录启动新版，以便清理构建目录后 Launcher 仍能运行 Metal 编译。

```sh
TMPDIR="$(getconf DARWIN_USER_TEMP_DIR)" open -n "/Applications/MNG Launcher.app"
```

确认新版能打开、版本号正确后，清理临时目录和旧版备份。本机版使用 ad hoc 签名，公开发行版走 Developer ID 签名和 Apple 公证流程。 [Launcher 发行说明](docs/builder-app.md)

## 存储与更新

游戏数据可以保留在 App 的 `Contents/Helpers/`，同时把构建工作目录放在外接 APFS 卷。这种布局下，日常游玩可以拔盘，更新时再挂载工作卷。保留目录中的已验证游戏数据、着色器和管线缓存，供 Launcher 下次复用。已安装 App 和工作目录的签名数据包匹配时，更新会优先在 App 所在的 APFS 卷上克隆已有 RomFS，省去约 26 GB 的跨盘复制。日志在工作目录的 `logs/` 下。

## 运行回归测试

存储测试会模拟清理和移动游戏的工作目录。把 `TMPDIR` 设在被测源码树内时，这些模拟目录会触发对源码树的保护，导致测试失败。若需要把临时文件集中在当前工作区，用一个独立的 Git worktree 测试待验证的提交，并让 `TMPDIR` 和被测检出目录处于同一级。

在仓库根目录执行以下命令。测试运行在 `HEAD` 的独立检出中，请先提交要验证的改动。

```sh
(
  set -e
  check_root=$(mktemp -d "$PWD/.oot-check.XXXXXX")
  mkdir "$check_root/temp"
  export TMPDIR="$check_root/temp" UV_CACHE_DIR="$check_root/uv-cache"
  export PYTHONDONTWRITEBYTECODE=1
  git worktree add --detach "$check_root/source" HEAD
  uv venv --python 3.14 "$check_root/.venv"
  cd "$check_root/source"
  uv pip install --python ../.venv/bin/python \
    -r games/totk/requirements.txt -r games/oot/requirements.txt
  make check PYTHON='uv run --offline --python ../.venv/bin/python python -B'
  uv run --offline --python ../.venv/bin/python python -B -m unittest discover -s games/oot/tests
  xcrun swift test --package-path tools/builder_app \
    --scratch-path "$check_root/swift" --cache-path "$check_root/swift-cache" \
    --config-path "$check_root/swift-config" --security-path "$check_root/swift-security" \
    -Xswiftc -module-cache-path -Xswiftc "$check_root/swift-modules"
  cd -
  git worktree remove "$check_root/source"
  find -P "$check_root" -depth -delete
)
```

## 上游同步与维护

**维护范围。** 本仓库只维护 macOS 桌面版《时之笛》。上游同步只审查并合入影响《时之笛》的改动，包括它实际使用的共享运行时和构建工具。与《时之笛》无关的改动可跳过审查和合并。

1. **工作流检查上游着色器清单。** GitHub Actions 每天北京时间 09:17 检查上游 `main`，11:43 和 15:53 各补查一次。仅监控 `games/oot/assets/shader_list.tsv`，命中时在本 fork 创建 Issue 并列出相关提交。原有分类规则保留在脚本中，定时与手动监测均使用清单路径筛选。工作流配置将已同步的 `89e6683f` 记为基准，每次从上游首父历史可到达的最新基准、Actions 缓存游标或 Issue 检查点继续扫描。扫描成功后更新缓存，包括未命中的批次。缓存过期后，仍可从工作流基准或最近一次通知的检查点继续。 [上游监测工作流](https://github.com/zplzmzmpl/MacNativeGames/actions/workflows/watch-oot-upstream.yml)
2. **处理 Issue 并融合代码。** 核对上游提交中与《时之笛》相关的部分，按下方要求审查同步后的完整差异，包括手工解决冲突的部分。合并前修正发现的问题，并运行 `make check` 和改动涉及的专项测试。 [本机回归测试步骤](#运行回归测试)
3. **记录更新并回复 Issue。** 在 `CHANGELOG.md` 记录融合范围、取舍和验证结果。在原 Issue 回复处理结果，注明已处理并附上相关提交。 [更新记录](CHANGELOG.md)
4. **构建并替换本机 Launcher。** 从本次同步的 Git 提交构建新版 Launcher，核对签名和内置资源后，备份并替换 `/Applications/MNG Launcher.app`。打开新版确认能启动且版本正确，再清理构建文件和旧版备份。 [本机 Launcher 构建步骤](#构建本机版-launcher)

### 合并前代码审查

- 删除复述代码的注释、重复说明、已失效的注释和注释掉的废弃代码。历史经过和讨论原话放在提交记录、Issue 或维护文档中。
- 保留能解释设计原因、兼容要求、边界条件、资源生命周期和同步约束的注释，随实现更新。保留许可证、来源声明和工具指令。
- 用清晰的命名、直接的控制流和职责明确的函数表达意图。避免长串嵌套条件和重复实现，同一规则尽量由一处定义。重构时核对现有调用、配置和错误路径。
- 由维护者在合并前确认上述要求和测试均已满足。有待修正的问题时，先修正再合并，或暂缓该部分改动。

GitHub 高负载时可能延迟或跳过定时任务，之后的成功扫描会覆盖漏跑区间。Actions 的运行摘要显示触发时段、实际开始时间和比较范围。手动勾选 `dry_run` 可预览结果，Issue 和扫描游标都不会写入。公共仓库连续 60 天没有活动时，GitHub 会自动停用定时工作流，可在 Actions 页面重新启用。 [GitHub 定时触发说明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

## 上游与许可

上游是 [ly05010419/MacNativeGames](https://github.com/ly05010419/MacNativeGames)。项目许可、第三方组件和《时之笛》的来源记录见下列文件。构建的游戏 App 供本人使用。

[LICENSE](LICENSE) · [第三方声明](THIRD_PARTY_NOTICES.md) · [《时之笛》源码来源](games/oot/third_party/COPIES.md)
