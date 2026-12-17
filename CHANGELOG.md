# 更新记录

## 2026-12-17 · 《时之笛》管线清单补录

- 从两批上游贡献补录 14 条渲染管线、10 条计算管线、1 条网格管线和 2 条着色器变体。清单校验通过，保留已有条目和顺序。 [12 月 7 日](https://github.com/ly05010419/MacNativeGames/commit/86397d2c0d2a007c93af10cbd3e8043226e8eba3) · [12 月 16 日](https://github.com/ly05010419/MacNativeGames/commit/d18f1deba812683bc9e9a655440fe92119543e9d)

## 2026-12-16 · macOS 更新后的管线归档复用

- macOS 版本或构建号变化时，《时之笛》保留 GPU 和归档格式匹配的普通与 Metal 4 管线归档，由 Metal 逐条验证。更新仍会按当前系统环境校验整包。Metal 4 文件损坏时，跳过该文件并重编所需管线。
- OCR 审查后保留尚未全部验证的旧归档标记。游戏读取旧归档未命中时，先查找 App 随附、为当前系统验证过的归档。打包日志分别统计 Metal 实际校验的旧条目、命中条目和未校验条目。同时修正了缓存迁移来源选择、旧着色器库清单的校验、Launcher 日志路径识别和签名错误传递。
- 在 Apple M5 的 macOS 27.3（26C62）上，用现有 ShaderData 核对 macOS 27.2.1（26B131）游玩缓存中 123 条与当前清单匹配的网格管线。5 条直接命中，118 条成功补编。Metal 4 对照测试模拟旧系统标记，两条管线复用，一条损坏归档对应的管线成功补编。29 项管线相关测试通过。原打包工作卷未挂载，整套归档的命中率和更新时间待验证。
- 审查修复后，70 项专项测试通过，OoT 原生运行时编译成功。Apple M5 实机成功打开已安装的 Metal 4 归档，并拒绝了截断副本。

## 2026-12-15 · 《时之笛》构建诊断、管线缓存与本机版 Launcher 1.2.2

- 打包、更新和补全着色器失败时会显示出错步骤、日志路径和可用的日志尾部。Launcher 能打开 Metal 编译失败指向的日志，App 和 ShaderData 的签名校验失败会显示 codesign 的诊断。 [步骤日志](https://github.com/ly05010419/MacNativeGames/commit/b3dc488c902470bfc41cf96a5ff91187aae35c42) · [日志路径识别](https://github.com/ly05010419/MacNativeGames/commit/e47a9f36101ff3f9bedd3baeeb54d9debc1edccc) · [签名诊断](https://github.com/ly05010419/MacNativeGames/commit/781a5567d301e146b689615567a44e2eb7dc2392)
- 同步两批《时之笛》清单，共 258 条常规渲染管线、6 条 Tile 读取管线、10 条计算管线和 17 条网格管线。保留原有记录及顺序。 [12 月 13 日](https://github.com/ly05010419/MacNativeGames/commit/dbb54c9dedb3dd61bdeba37ce437d30ba93c388c) · [12 月 14 日](https://github.com/ly05010419/MacNativeGames/commit/d16180d301fb4dff2ec787743f249c22bd530648)
- Metal 编译选项相同时，编译器升级仅补编缺失或损坏的库。当前编译器写入 `compiler.txt`，库文件和摘要相同时可复用 ShaderData 签名和管线校验结果。选项变化会保留旧库目录并重编。 [上游库复用](https://github.com/ly05010419/MacNativeGames/commit/cb95aff660ed2d27962e81e2043adddaf8fa871d)
- 翻译链或上下文变化后，新 `rt-*` 目录缺少 Metal 4 归档时，会把最近更新的同卷 `pipelines-mtl4/` 归档连同索引一起重命名迁入。 [上游缓存迁移](https://github.com/ly05010419/MacNativeGames/commit/6959696b7deadd35a2682fd7809ea6a2450a3a83)
- `make check` 的 1,104 项 Python 测试中，1,087 项通过、16 项跳过、1 项为预期失败。14 项 C 检查、84 项 OoT 测试和 3 项 Launcher Swift 测试通过。291 条新增管线均通过清单校验，并能用合成索引解析。用本机 Metal 编译器和已签名的测试包模拟升级，确认版本变化时沿用原签名，损坏一个库时只补编该库。真实游戏更新和启动待实测。

## 2026-12-12 · 《时之笛》更新入口与着色器校验日志

- 本机 Launcher 1.2.1 的游戏卡片统一显示「更新」。需要重新准备着色器时，卡片和进度区会提示更新可能较慢，无需重新导入游戏文件。「完整打包」和「补全着色器」仍有独立入口。
- 更新日志分别记录种子和 Metal 库的文件身份检查、回退哈希、验证记录读写，以及两份翻译器的 SHA-256 校验耗时。仅状态变更时间变化的文件仍会重新计算摘要。 [查看日志字段](README.md#安装与更新)

## 2026-12-10 · ShaderData 分组复用与本机版 Launcher 1.2.1

- 极速更新根据已验证的文件名、内容摘要和分片布局，独立复用种子镜像与 Metal 库镜像。每组分别记录复用数、重写数和耗时。新 ShaderData 包在临时目录签名，通过严格校验后才发布。 [安装与更新](README.md#安装与更新)
- 在本机 APFS 上用真实游戏资源的隔离副本跑了同输入对照。仅种子清单元数据变化时，ShaderData 阶段由 30.8 秒降至 14.4 秒，5 个分片全部复用，两版分片和打包清单的 SHA-256 逐项一致。输入无变化时，沿用现有签名耗时 0.2 秒。
- 隔离 Launcher 更新验证了种子分片损坏、库分片缺失和严格校验失败后的重试。成功更新的 App 与 ShaderData 均通过严格签名校验。82 项着色器、打包和回滚专项测试通过。
- 本机 Launcher 沿用 1.2.1，随包源码包含这次 ShaderData 优化。

## 2026-12-10 · 《时之笛》着色器清单同步

- 新增 1 个着色器变体、25 条计算管线、88 条常规渲染管线、9 条 Tile 读取管线和 2 条网格管线。保留原有记录及顺序，清单通过去重和绑定状态校验，已导出标题与游戏预热清单。 [上游提交](https://github.com/ly05010419/MacNativeGames/commit/89e6683f7b58311ec2ff0ceaba915128b15408fa)

## 2026-12-09 · 坏资源诊断与本机版 Launcher 1.2.1

- 游戏首次打开 `.zs` 资源时检查 zstd 文件头。文件头异常会记录资源路径，方便核对模组或重新导出游戏。 [上游诊断](https://github.com/ly05010419/MacNativeGames/commit/200b8bb632f62663f2ec958a9e33ec67cedb2028)
- Launcher 打包在运行时构建输入一致时复用上一版通过校验的二进制，并将新 manifest 绑定到当前源码提交。输入变化、旧版无指纹或产物校验失败时重新编译和签名。 [本机 Launcher 构建步骤](README.md#构建本机版-launcher)
- 两次隔离打包验证了跨提交复用，两个程序逐字节相同。篡改产物或更换编译选项均触发重编。合成 RomFS 验证原资源和模组覆盖各报一次，读取字节保持原样。C 回归通过，Python 全量回归的一处着色器路径断言在原始提交 `1fcccc82` 上也失败。

## 2026-12-07 · 极速更新与本机版 Launcher 1.2

- 管线归档按差异发布。较新的归档覆盖重复的旧记录，暂存结果通过校验后才替换变化的文件。内容相同的索引保留原文件。
- 运行时、着色器、管线清单、GPU、系统和归档格式完全匹配，且签名包完整时，极速更新移用已安装的管线包，跳过 Metal 逐条复核、管线包签名和跨卷复制。
- 打包逐个检查着色器资源的文件身份，复用已验证的摘要。只对新增或身份变化的文件重算摘要。
- 着色器镜像和管线包按归一化后的库清单复用。只改编库脚本时，现有签名包可继续使用。已用 4.26 GiB 旧签名包的隔离副本验证迁移。
- Launcher 卡片和 macOS 游戏图标统一使用本机的 `local-assets` 封面。图标随 Launcher 一起生成，更新游戏时直接复用。
- 在 M5 上使用真实游戏缓存的隔离副本复核了 29,982 条归档记录，失败 0 条。相同输入的第二轮在 0.21 秒内完成管线包复用与测试 App 的替换。热缓存下核验了 170,051 个着色器资源，重算摘要 0 个。

## 2026-12-07 · 极速更新和本机版 Launcher 1.1.24

- **极速更新。** 标题前要预热的 Metal 4 管线每个归档最多 1,024 条。编译开始时即占用名额，让并行编译也遵守同一上限，下次更新可直接复用归档。 [上游归档修复](https://github.com/ly05010419/MacNativeGames/commit/baf329d2daae58122b4a7ef56cc2494ab528f13f)
- **Launcher 进度。** 同一步骤切到新批次后，按当前批次的计数和耗时估算剩余时间。打包中后续步骤仍使用本机记录的耗时。 [上游估算修复](https://github.com/ly05010419/MacNativeGames/commit/831f9591f973259da3da8ffc23e35889395a398e)
- **归档验证。** 使用本机游戏的清单、着色器和旧缓存副本，连续运行两次极速更新的管线归档步骤。首轮重编 3,197 条，分成 1,024、1,024、1,024、121 和 4 条。第二轮 Metal 4 缓存命中 32,997 次，新编 0 条，标题前常驻管线阶段耗时 5.5 秒。两轮均通过管线完整性检查。 [归档修复提交](https://github.com/zplzmzmpl/MacNativeGames/commit/6d6f7c5c)
- **回归与本机安装。** 回放上游报告的两批计数，管线步骤的剩余时间由 27 分 21 秒降至约 58 秒。`make check` 的 1,084 项 Python 测试中，1,067 项通过、16 项跳过、1 项为预期失败，14 项 C 检查通过。Launcher 1.1.24 已从 `9fce7a9e` 构建并替换，确认窗口可打开，应用签名及内置资源哈希均通过校验。完整游戏 App 更新仍待实测。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/9fce7a9e83cd5916ae995a8ddfee1de9475b8d93)

## 2026-12-07 · 《时之笛》上游同步和本机版 Launcher 1.1.23

- **着色器清单。** 新增 4 个着色器变体、156 条计算管线、61 条渲染管线、4 条 Tile 读取管线和 8 条网格管线。保留原有条目，清单通过去重和绑定状态检查，已导出标题与游戏的预热清单。 [上游清单](https://github.com/ly05010419/MacNativeGames/commit/bef2769081edbba959c3862988392894710c9dde)
- **线程调度。** 抢占信号一经处理，就允许再次通知核心持有者。退出系统调用前检查是否应让出虚拟核心，物理别名映射操作期间释放虚拟核心，供其他线程运行。 [上游调度修复](https://github.com/ly05010419/MacNativeGames/commit/243a20f4a5510fd4449229539aa2170b1e02e195)
- **图形。** 地形法线贴图在 GPU 完成且最近两帧无重绘后写回，供游戏搬移纹理时读取。写回保留更新的 CPU 数据，等待仍在渲染的同址替代纹理。连续读写同一深度附件的绘制可共享一张快照，屏障、清除或通道切换后重新取样。可用 `flag dsnap_reuse 0` 关闭复用。 [上游地形写回](https://github.com/ly05010419/MacNativeGames/commit/4848e09d9206b96ac1dc03624173e9debab778e2) · [上游深度快照](https://github.com/ly05010419/MacNativeGames/commit/668ba63ad4cd8ee69f89b2af4ea551cd69b9fe51)
- **输入和负载显示。** 部分 Switch 模式手柄的摇杆或体感读数异常时可使用 HID 报告。确认原生摇杆读数有误后，HID 报告超时会释放对应轴。macOS 未标明支持状态的第三方蓝牙手柄可按设备 ID 配置直读。帧率详细信息支持 S、P、E 三档 CPU 核心。 [HID 直读配置](docs/controls.zh-CN.md) · [上游手柄修复](https://github.com/ly05010419/MacNativeGames/commit/b4a7467e0eaaa295d0eb563a16f308824202d750) · [上游负载显示](https://github.com/ly05010419/MacNativeGames/commit/cbdb54f77b4ca0c419e6b2d3f6c7b2fbcd31d1cf)
- **同步范围。** 合入 Issue 所列五项和两项供《时之笛》使用的共享改动。其他游戏的功能和多游戏 Launcher 改动跳过。上游 Launcher 的模组页断言已由本 fork 的模组测试覆盖。 [Issue #15](https://github.com/zplzmzmpl/MacNativeGames/issues/15) · [上游比较](https://github.com/ly05010419/MacNativeGames/compare/aa86ba89cb0afafeaa5d304699966ece95e6b36c...047265f4d8dbedd6c58315e551ff0a181c64514b)
- **本机验证。** `make check` 的 1,080 项 Python 测试中，1,063 项通过、16 项跳过，欧洲葡萄牙语用例为预期失败。14 项 C 检查通过。抢占、手柄路由和深度快照规则专项通过，HUD 探针通过 731 项检查。启用 Metal API 校验后，地形写回、深度与模板清除、深度输出、绘制屏障和纹理槽位探针通过。游戏 App 更新、实机游玩和实体手柄仍待验证。 [回归测试步骤](README.md#运行回归测试)
- **本机安装。** 从 `459e3a34` 构建并替换 Launcher 1.1.23，已确认新版窗口打开。App 签名、内置源码和离线包通过校验，Launcher 和两个内置《时之笛》程序均为 arm64，最低支持 macOS 26.0。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/459e3a34844f55f33f904935f3c9a0ffd09e1182)

## 2026-12-05 · 《时之笛》图形修复和本机版 Launcher 1.1.22

- **纹理表。** 全量验证时，已释放的纹理编号仍优先跟随共享存储中布局相同的有效纹理。找不到有效纹理时留空，避免反复创建临时纹理并触发下一次全量验证。可用 `flag dead_dummy 0` 恢复原有行为，或用 `OOT_SER_BUMP_SITES=1` 定位频繁更新纹理序号的调用。 [上游纹理表修复](https://github.com/ly05010419/MacNativeGames/commit/11c3cdb8043eb00fb45e49d29436760cfaae24c9)
- **虚拟内存池。** 描述符验证和网格批处理只对涉及独立地址映射的缓冲区采用保守路径，虚拟地址和物理地址两侧均计入。对于游戏的 4 KiB 对齐内存，在虚拟池尚未交出地址且首次请求覆盖整池时，可直接共享同一地址。已有引用、部分映射和后续更换共享存储均有检查。 [上游别名范围](https://github.com/ly05010419/MacNativeGames/commit/d70ca5ba8f729916cc75c75786cfe8fe919f7883) · [上游整池映射](https://github.com/ly05010419/MacNativeGames/commit/aa86ba89cb0afafeaa5d304699966ece95e6b36c)
- **地形写回。** 修复重建纹理时过早释放 Metal 纹理包装对象的问题。原版 1.1.21 能复现崩溃，修复后读回最新的 GPU 渲染结果，并保留后写入的 CPU 数据。 [修复提交](https://github.com/zplzmzmpl/MacNativeGames/commit/9ee4835339594545a7f443cbc96105c91f819fe3)
- **暂缓范围。** 「模型选择」、选中后即时换模，以及该模组依赖的 ExeFS 段扩展暂缓。上游即时换模依赖本 fork 已移除的 VR 客体调用钩子，移植后还需验证换模和退出暂停的路径。 [Issue #14](https://github.com/zplzmzmpl/MacNativeGames/issues/14)
- **本机验证。** `make check` 的 1,078 项 Python 测试中，1,061 项通过、16 项跳过，欧洲葡萄牙语用例为预期失败。14 项 C 检查通过。Apple M5 上开启 Metal API 校验，虚拟池、描述符验证、网格批处理、地形写回、缓冲区别名复制和纹理槽位探针全部通过。虚拟池的 512 MiB 文件后备变体也通过。游戏 App 更新和游戏内帧率待实测。 [回归测试步骤](README.md#运行回归测试)
- **本机安装。** 从 `9ee48353` 构建并替换 Launcher 1.1.22，已确认新版窗口打开。App 签名、内置源码和离线包通过校验，两个内置《时之笛》程序均为 arm64，最低支持 macOS 26.0。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/9ee4835339594545a7f443cbc96105c91f819fe3)

## 2026-12-05 · 《时之笛》上游同步和本机版 Launcher 1.1.21

- **游戏卡片。** 更新游戏或补全着色器完成后，留在 Launcher，等玩家点击「启动游戏」。完成提示只显示更新或打包结果。
- **模组。** 《时之笛》卡片新增「模组」页，支持应用 RomFS 模组。v131072 的 ExeFS 代码补丁在完整打包时合入。启用或停用代码模组后，重新导入原始游戏文件即可发起完整打包。极速更新、快速更新和补全着色器保留上次打包的补丁。合入的补丁范围会与运行时的游戏补丁做冲突检查。 [上游改动](https://github.com/ly05010419/MacNativeGames/commit/d70cf8f2fc69536bbef220f8d27ed993d63404ce) · [Issue #13](https://github.com/zplzmzmpl/MacNativeGames/issues/13)
- **同步范围。** 保留本 fork 的 macOS Launcher 界面和打包入口。《旷野之息》高帧率快捷选择黑帧的修复只在该游戏的编译分支生效，本次跳过该提交。 [上游改动](https://github.com/ly05010419/MacNativeGames/commit/bb18838e1010858780fb5ba19cce581ac1609ea4) · [Issue #12](https://github.com/zplzmzmpl/MacNativeGames/issues/12)
- **本机验证。** `make check` 的 1,077 项 Python 测试中，1,060 项通过、16 项跳过，欧洲葡萄牙语用例为预期失败。14 项 C 检查和 28 项 Mod 专项测试通过。使用已安装的 v131072 游戏数据，在隔离库中验证了 RomFS 模组的应用和撤销。原版 `main` 的重写哈希保持一致，包含合成补丁的 `main` 通过结构检查，写入的两个数据字原样保留。游戏内模组效果待实测。 [回归测试步骤](README.md#运行回归测试)
- **本机安装。** 从 `615fc83a` 构建并安装 Launcher 1.1.21，已确认新版窗口打开。应用签名、内置源码与离线包的 SHA-256 均通过校验。Launcher 和两个内置《时之笛》程序均为 arm64，最低支持 macOS 26.0。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/615fc83ad3c87068416a74ef802cf6c074194d5f)

## 2026-12-04 · 《时之笛》桌面版上游同步和本机版 Launcher 1.1.20

- **存档同步。** 按游戏用户记录同步目录的真实路径。切换到空目录后，首次存档从第 1 代上传。切换到已有存档的目录时，先读取该目录的存档并备份本地档；远程副本不完整时继续保留本地档。旧版状态沿用首次启动时所选的目录，并保留原有代次、哈希和冲突标记。 [上游修复](https://github.com/ly05010419/MacNativeGames/commit/a384ccc85e085272bbdda89db9296f93d679aa3e) · [Issue #10](https://github.com/zplzmzmpl/MacNativeGames/issues/10)
- **着色器清单。** 新增 3 个变体、2 条绑定状态、1,436 条计算管线、49 条常规渲染管线、5 条 Tile 读取管线和 135 条网格管线。上游报告的 54 条渲染管线包括这两类渲染记录。保留原清单全部条目及其顺序。 [上游清单](https://github.com/ly05010419/MacNativeGames/commit/a87120e1df4871b5fdd6b890a5537ca2c0971277) · [Issue #11](https://github.com/zplzmzmpl/MacNativeGames/issues/11)
- **同步范围。** 合入《时之笛》的存档实现和着色器数据，跳过其他游戏及《火焰之纹章》接入所涉的共用工具和测试改动。
- **本机验证。** `make check` 的 1,040 项 Python 测试中，1,023 项通过、16 项跳过，欧洲葡萄牙语用例为预期失败。14 项 C 检查通过。《时之笛》桌面运行时的 4 项合成存档回归和 26 项着色器专项测试通过。清单通过格式、去重和绑定状态检查，已导出标题与游戏预热清单，全部 1,625 条新增管线均可用合成着色器索引解析。真实存档、iCloud 同步和游戏内 Metal 管线预热未实测。 [回归测试步骤](README.md#运行回归测试)
- **本机安装。** 从 `e38f926c` 构建并安装 Launcher 1.1.20，已确认新版窗口打开。应用签名、内置源码与离线包哈希均通过校验。Launcher 和随附的两个《时之笛》程序均为 arm64，最低支持 macOS 26.0。游戏 App 尚未更新。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/e38f926cb7f49f404c8725287b9a6fd92c5bfbd9)

## 2026-12-03 · 本机版 Launcher 1.1.19

- 《时之笛》优先使用本机封面。本机版构建会读取 `local-assets/covers/oot.jpg`，也可沿用模板中已有的封面。 [本机构建步骤](README.md#构建本机版-launcher)

## 2026-12-03 · 《时之笛》上游同步和本机版 Launcher 1.1.18

- **地形渲染。** 销毁后重新创建的地形纹理可复用同一布局下尚未写回的最新 GPU 渲染结果。布局不匹配或 CPU 已更新纹理数据时，仍从内存池读取。修复地形法线贴图读到旧数据造成的交叉条纹。 [上游纹理修复](https://github.com/ly05010419/MacNativeGames/commit/ed067d8106d8777e2afcc341cc9b06ad19029375)
- **诊断日志。** 快速打包版和开启诊断模式的完整版默认记录 260×260 地形纹理的上传、渲染和写回。显式设置的 `DM_NVN_TILELOG` 值优先。 [上游诊断日志](https://github.com/ly05010419/MacNativeGames/commit/6888d58fb05e9be88a6755270f271e3e94bf04c0)
- **不限帧模式。** macOS 默认上限从 144 FPS 提高到 165 FPS。可用 `TOTK_UNCAPPED_HZ` 调整，最高为 240 FPS。 [上游帧率改动](https://github.com/ly05010419/MacNativeGames/commit/c4aa1edfb47ff9bfab237d7c0ee19d7902016a77)
- **同步范围。** 合入 Issue 列出的三项桌面运行时改动。上游 Launcher 的封面与版本说明属于多游戏界面，跳过。 [上游比较](https://github.com/ly05010419/MacNativeGames/compare/4352aaf7b31cc32aaf8959057bc544dd0e9e8a5d...ed067d8106d8777e2afcc341cc9b06ad19029375) · [Issue #9](https://github.com/zplzmzmpl/MacNativeGames/issues/9)
- **本机验证。** `make check` 的 1,036 项 Python 测试中，1,019 项通过、16 项跳过，欧洲葡萄牙语用例为预期失败。14 项 C 检查通过。在 Apple M5 上启用 Metal API 校验，`probe-gpu-writeback` 通过 22 项检查，覆盖重建后读回最新 GPU 像素、保留后续 CPU 写入及按渲染顺序写回。 [回归测试步骤](README.md#运行回归测试)
- **本机安装。** 从 `015d26e4` 构建 Launcher 1.1.18，已替换并确认窗口打开。校验了应用签名、内置源码和离线包哈希。两个内置程序均为 arm64，最低系统版本为 macOS 26.0。游戏 App 更新和游戏内长时间游玩待验证。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/015d26e4ede90e37026a3551605d6baf669475cf)

## 2026-12-02 · 《时之笛》上游同步和本机版 Launcher 1.1.17

- **锁帧和显示节拍。** 新增 45 FPS 档位。90 Hz 显示器每两次刷新显示一帧，刷新率无法被 45 整除时由游戏时钟计时。显示链路会让跨多次刷新的画面至少持续一个完整出图周期，减少延迟帧引起的长短帧交替。可用 `DM_PRESENT_HOLD=0` 恢复原来的呈现方式。 [显示节拍修复](https://github.com/ly05010419/MacNativeGames/commit/489aa4d42293d93f57951a0d3f303bf0ad4bbb67) · [45 FPS 档位](https://github.com/ly05010419/MacNativeGames/commit/4352aaf7b31cc32aaf8959057bc544dd0e9e8a5d)
- **应用语言。** 《时之笛》新增波兰语映射，游戏 App 在 macOS 中声明其资源支持的 13 种语言。Launcher 自身可选择英语或简体中文。现有游戏资源仅提供巴西葡萄牙语，欧洲葡萄牙语的映射仍是已知缺口。 [游戏语言](https://github.com/ly05010419/MacNativeGames/commit/216f8f61e54d31af2c718443421ef00caf7bc29e) · [Launcher 语言](https://github.com/ly05010419/MacNativeGames/commit/de1492dadec2)
- **手柄。** 以 `Pro Controller` 名称连接的 Switch 模式手柄按键帽标签映射 A/B/X/Y。 [共享识别修复](https://github.com/ly05010419/MacNativeGames/commit/d9ca126dbb42b6644a6a0bbef47a1bf33dc87dad)
- **着色器清单。** 合入 3 个着色器变体、1,617 条计算管线、42 条渲染管线和 213 条网格管线。通过清单格式、重复项和绑定状态检查，已导出标题与游戏预热清单。 [第一批清单](https://github.com/ly05010419/MacNativeGames/commit/a92ed7002e63731e0cdfcf3191ea91b2fe87d94a) · [第二批清单](https://github.com/ly05010419/MacNativeGames/commit/d3d88db0e47e20560754a60a3cee961d405acf39)
- **同步范围。** 按完整比较范围核对《时之笛》桌面版和共享代码。多游戏 Launcher 接入、GameTDB 封面、iOS 配置读取和其他游戏的专用改动跳过。《时之笛》已有退出时的管线写入、5 µs 编码等待和省内存模式。 [上游比较](https://github.com/ly05010419/MacNativeGames/compare/122cabc4233d634d39fe845e59f13f8b1e42ce97...4352aaf7b31cc32aaf8959057bc544dd0e9e8a5d) · [Issue #8](https://github.com/zplzmzmpl/MacNativeGames/issues/8)
- **本机验证。** `make check` 的 1,035 项 Python 测试中，1,018 项通过、16 项跳过，欧洲葡萄牙语用例为预期失败。14 项 C 检查全部通过。帧节奏专项覆盖 240 种组合，并复现了旧呈现逻辑的长短帧交替。 [本机回归测试步骤](README.md#运行回归测试)
- **本机安装。** 从 `4b8534cd` 构建并安装 Launcher 1.1.17，已确认窗口正常打开。App 签名、内置源码和离线包哈希、两个内置程序的签名与 macOS 26.0 最低版本均通过校验。外接工作卷未挂载，游戏 App 更新与实机游玩待验证。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/4b8534cd9631cb28dd419d4e62ef7afb7d52d4f5)

## 2026-12-02 · 《时之笛》上游同步和本机版 Launcher 1.1.16

- **App 图标。** 完整打包、运行时更新和着色器更新都会用 macOS 本地生成《时之笛》的原创图标。复用旧工作目录时会替换旧商店图片，图标生成失败时回退到系统图标。 [上游图标改动](https://github.com/ly05010419/MacNativeGames/commit/dab0fe2475321c0838b2a7adbc4f01e2bde8f117)
- **Launcher 资源。** 游戏卡片读取已安装游戏 App 的图标。复制旧版 Launcher 作为构建模板时，移除旧封面、相关景深资源和离线包里的商店图片。 [本机构建步骤](README.md#构建本机版-launcher)
- **同步范围。** 沿用本 fork 的 macOS Launcher 和《时之笛》构建入口。上游重新公开的多游戏 Launcher 及两批其他游戏的接入未合并。 [上游 Launcher 源码](https://github.com/ly05010419/MacNativeGames/tree/122cabc4233d634d39fe845e59f13f8b1e42ce97/launcher) · [Issue #7](https://github.com/zplzmzmpl/MacNativeGames/issues/7)
- **本机验证。** `make check` 的 1,023 项 Python 测试中，1,006 项通过、17 项跳过，14 项 C 检查全部通过。图标、离线依赖、更新与 Launcher 源码打包的 44 项专项测试通过。已在禁止外部网络连接的环境生成 1024×1024 图标，并验证可从清理后的离线包安装《时之笛》所需依赖。 [本机回归测试步骤](README.md#运行回归测试)
- **本机安装。** 从 `6908640f` 构建并安装 Launcher 1.1.16，已确认窗口正常打开。App 签名、内置源码和离线包哈希、两个内置程序的签名及 macOS 26.0 最低版本均通过校验。外接工作卷未挂载，已安装的游戏 App 尚未更新。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/6908640f1312deb15da3720d388590682be72121)

## 2026-12-01 · 上游监控补跑

- 保留北京时间 09:17 的定时检查，增加 11:43 和 15:53 两个补跑时段。运行摘要显示触发时段、实际开始时间和上游比较范围。 [Actions 运行记录](https://github.com/zplzmzmpl/MacNativeGames/actions/workflows/watch-oot-upstream.yml)
- 读取 Issue 和抓取上游失败时自动重试，浅克隆缺失比较所需的提交时补齐历史。多个触发沿用最近一条监测 Issue 的检查点，避免重复提醒。监控范围补入《时之笛》使用的共享打包、着色器汇总工具，并排除单独的 iOS 源码和预编译目录。 [上游同步流程](README.md#上游同步与维护)

## 2026-12-01 · 《时之笛》上游同步和本机版 Launcher 1.1.15

- **着色器清单。** 新增 19 个着色器变体、1 个绑定状态、46 条渲染管线、4 条 Tile 读取管线和 97 条网格管线。清单通过格式、重复项和绑定状态校验，标题与游戏预热清单均已导出。 [常规清单](https://github.com/ly05010419/MacNativeGames/commit/a2b70a3c3c94e51212d30404918c35a4c0b40f4e) · [网格管线清单](https://github.com/ly05010419/MacNativeGames/commit/3d828d7315c2975105489d25342afe558597cd43)
- **管线贡献。** 将游玩时构建且清单没有的网格与计算管线写入贡献文件。合并工具按管线引用的着色器归属处理，已被应用预热清单覆盖的记录可从待发送文件移出。自动发送继续由游戏内原有的贡献选项控制。 [上游管线贡献修复](https://github.com/ly05010419/MacNativeGames/commit/68c61df42cda0276cef4aa02559978fe0576acb9)
- **macOS 27 字体回退。** 系统暂时无法提供等宽字体时，FPS 面板与曲线使用默认字体，设置页稍后重试测量，避免刷新时抛出异常。 [上游字体修复](https://github.com/ly05010419/MacNativeGames/commit/7b9d3e8d8963a8ea7febcb889ae67f776abbe158)
- **同步范围。** 跳过以《旷野之息》1.9.0 的渲染通道和合成着色器为依据的抗锯齿粒子拖影修复。 [上游抗锯齿改动](https://github.com/ly05010419/MacNativeGames/commit/f8afa973be07550ea065e6ee9f7681ea255ea9d1) · [Issue #6](https://github.com/zplzmzmpl/MacNativeGames/issues/6)
- **本机验证。** 在独立检出中运行 `make check`，1,022 项 Python 测试中 1,005 项通过、17 项跳过，14 项 C 检查全部通过。21 项专项测试覆盖网格与计算管线的合并、已收录记录的清理和 AppKit 返回空字体的场景。 [本机回归测试步骤](README.md#运行回归测试)
- **本机安装。** 从 `51cc49ce` 构建并安装 Launcher 1.1.15，核对 App 签名、源码与离线包哈希，以及两个内置程序的签名和 macOS 26.0 最低版本，已确认新版窗口可打开。外接工作卷未挂载，游戏 App 更新、实机游玩和贡献上传尚未验证。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/51cc49ceca859b86b9a2141594c6a9b26cf2459c)

## 2026-11-30 · 《时之笛》上游同步和本机版 Launcher 1.1.14

- **着色器清单。** 合入 63 个着色器变体、5 个绑定状态、117 条渲染管线和 1 条 Tile 读取管线。清单通过格式、重复项和绑定状态校验，标题与游戏预热清单均可导出。 [第一批清单](https://github.com/ly05010419/MacNativeGames/commit/c9d8373c9541ca6d79e60e68c3370a38a321b626) · [第二批清单](https://github.com/ly05010419/MacNativeGames/commit/cb56a43e3de9000dad9c1bb33e82f818cb26db3f)
- **网格管线。** 游戏设置网格着色器后，后台按预热清单和本机记录的状态提前编译管线。首次绘制可接手后台编译的同一条管线。可用 `OOT_MESH_AHEAD=0` 关闭预编译。 [上游网格管线优化](https://github.com/ly05010419/MacNativeGames/commit/1e7a9b4b905e57a92f4dbbd49546da5b220ef7ec)
- **RomFS 校验。** 打包时检查每个 `.zs` 文件的 zstd 帧头，包括包内哈希已通过的文件和固定清单外的文件。遇到坏头会列出文件并提示重新导出。 [上游 RomFS 修复](https://github.com/ly05010419/MacNativeGames/commit/923cfe8fc93e5051ab7a6ea098b2464e18338b95)
- **全屏启动。** 支持 `--fullscreen` 和 `--windowed`，其次读取 `MNG_FULLSCREEN`，最后读取 `controls.txt` 旁的 `fullscreen.txt`。 [启动方法](games/oot/docs/install.zh-CN.md#第一次启动) · [上游全屏启动](https://github.com/ly05010419/MacNativeGames/commit/ec8e40205690641b02d23ec1da91d297bc7d060a)
- **同步范围。** 跳过依赖《王国之泪》1.4.3 HDR 场景的 MetalFX HDR 补帧改动。着色器清单和全屏接入限于《时之笛》。 [上游 HDR 补帧](https://github.com/ly05010419/MacNativeGames/commit/f307aa10ee62aabe465f9c9a41343476e92e2502) · [Issue #5](https://github.com/zplzmzmpl/MacNativeGames/issues/5)
- **本机验证。** 在独立检出中运行 `make check`，1,017 项 Python 测试中 1,000 项通过、17 项跳过，14 项 C 检查全部通过。网格管线、全屏启动及 RomFS 的 36 项专项测试全部通过。 [本机回归测试步骤](README.md#运行回归测试)
- **本机安装。** 从 `1658bd6a` 构建本机 Launcher 1.1.14，核对应用签名、内置源码和离线包的哈希，以及两个预编译程序的签名和 macOS 26.0 最低版本。已替换并确认窗口正常打开。外接工作卷未挂载，尚未更新游戏 App 或实测全屏与新区域的卡顿表现。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/1658bd6a28de641dce68ac678369b03b11cba035)

## 2026-11-29 · 本机版 Launcher 1.1.13

- 新版首次打开时显示本轮更新说明，点击右下角的版本号可再次查看。发现新版时，更新按钮先展示新版说明，再确认下载安装。
- 从 `9c9f91c8` 构建并安装。已验证首次启动显示说明、关闭后重启不重复弹出，以及点击版本号重新打开面板。
- 移除游戏卡片上调用旧后端命令的「检查着色器」入口。游戏更新按 Launcher 内置清单处理着色器和管线，快速打包版仍可使用「补全着色器」。
- 从 `d3aee1fe` 重新构建并替换本机 1.1.13。已核对原有更新说明及补充条目，也已验证游戏卡片的启动和极速更新入口。

## 2026-11-29 · 本机版 Launcher 1.1.12

- 「启动游戏」在启动请求处理期间及游戏运行时禁用。游戏退出或启动失败后可再次启动，从访达启动的游戏也会更新按钮状态。
- 移除「AI 问题助手」、打包错误页的问 AI 入口、内置终端和 SwiftTerm 依赖。
- 在本仓库维护 macOS Launcher 界面，基于上游最后一版公开源码适配本 fork 的《时之笛》后端。 [Launcher 源码](tools/builder_app)
- 从 `3f44c198` 构建并替换本机 Launcher 1.1.11。校验了 App 签名、内置源码和离线包，确认 1.1.12 窗口正常打开。 [构建所用源码](tools/builder_app)

## 2026-11-29 · 《时之笛》上游同步

- **深度快照。** 绘制采样当前深度附件时，如果该绘制只进行深度或模板测试，可省去整张附件的拷贝。写入深度或模板时仍使用快照。可用 `flag dsnap_skip_ro 0` 恢复原有快照判定。 [上游深度快照优化](https://github.com/ly05010419/MacNativeGames/commit/050daa2276fb0d8ab7acae6f66397d95222b0d51)
- **缩小画面。** 游戏画布大于实际出图尺寸时，Metal 按像素覆盖面积在线性光空间求平均，减轻细边缘的锯齿和变暗。采样范围每轴最多覆盖四个源像素的宽度，原尺寸和放大时继续使用双线性采样。可用 `TOTK_PRESENT_BOX=0` 在缩小时恢复双线性采样。 [上游缩放改动](https://github.com/ly05010419/MacNativeGames/commit/8652697e1ad795ee4b25874d4e945f1fdb25f862)
- **Switch 手柄。** 当 macOS GameController 的摇杆轴卡在零时，按每个轴的实际行程校准 HID 后备输入，使推到底能达到满幅值。切换来源或断开手柄时清除相应的校准。 [上游摇杆修复](https://github.com/ly05010419/MacNativeGames/commit/e2b5be619234190d2bce16144fca2271eb0272aa)
- **同步范围。** 跳过两项 HDR 窗口改动。《时之笛》的桌面构建未启用这两项所依赖的《王国之泪》1.4.3 HDR 路径。 [Issue #4](https://github.com/zplzmzmpl/MacNativeGames/issues/4) · [HDR 亮度映射](https://github.com/ly05010419/MacNativeGames/commit/3e0e1b193e199edd5c5d45a68a4f27868687a7d8) · [HDR 窗口切换](https://github.com/ly05010419/MacNativeGames/commit/e1fdab6cfe94896a95dc38a8d5a779a317ba07ac)
- **本机验证。** `make check` 的 998 项 Python 测试中，981 项通过、17 项跳过，14 项 C 检查全部通过。深度快照和摇杆专项检查通过，图形与手柄源码均编译为最低支持 macOS 26.0 的 arm64 对象。Apple M5 上，2K 棋盘格缩到 1080p 的合成测试中，出图 GPU 耗时中位数从 0.16 ms 增至 0.92 ms。本次未构建 Launcher，游戏内效果尚未实测。 [源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/b66ca33f9f4ced6d564346ed7145271ecfb5b0f1)

## 2026-11-28 · 本机版 Launcher 1.1.11

- **更新判定。** 游戏 App 记录打包时使用的清单哈希。已安装的源码提交和着色器、管线清单都与 Launcher 随附版本一致时，卡片显示「已是最新」并收起更新按钮，后台也会拦下重复请求。任一项有变化时，Launcher 会重新判定可用的更新方式。 [实现提交](https://github.com/zplzmzmpl/MacNativeGames/commit/edfecb0f755705ea9eb8848b66591042c167de53)
- **维护范围。** README 明确本仓库只维护 macOS 桌面版《时之笛》，同步范围包括它实际使用的共享代码。 [上游同步与维护](README.md#上游同步与维护)
- **本机验证。** Launcher 1.1.11 已安装并启动。用测试 App 验证了「已是最新」状态和重复请求拦截，实际安装的游戏 App 仍可极速更新。`make check` 的 989 项 Python 测试中，972 项通过、17 项跳过，14 项 C 检查全部通过。 [仓库测试入口](Makefile#L44)

## 2026-11-28 · 《时之笛》上游同步

- **着色器清单。** 新增 3 个着色器变体、1 个绑定状态、64 条渲染管线和 6 条 Tile 读取管线。已用项目工具核对新增管线的绑定状态并导出两份预热清单。 [上游清单](https://github.com/ly05010419/MacNativeGames/commit/cae491f769223be1c8961bac8035fb58c9459fbc)
- **打包图标。** 更新官方图标的固定地址和哈希。图标提取失败时清理工作目录里的残留图标，继续打包并使用系统默认图标。设备版构建记录在有图标时才收录图标信息。已验证无网络时能从 Launcher 离线包生成新图标。 [上游打包修复](https://github.com/ly05010419/MacNativeGames/commit/04e848efae505869cbdae60ae7fd08d1f5e19b29)
- **同步范围。** 本批跳过 VR、《旷野之息》HDR、Pokopia 内存池跟踪和其他游戏的构建与启动选项。《时之笛》已启用内存池重叠跟踪，Launcher 的游戏卡片可以直接启动游戏。 [Issue #3](https://github.com/zplzmzmpl/MacNativeGames/issues/3)

### 本机版 Launcher 1.1.10

- 从 `94b28a5a` 重编 `oot-native` 和 `oot-pool-sources-list`，最低系统版本均为 macOS 26.0。内置源码与离线包通过完整性校验，新版已在 `/Applications` 安装并启动。 [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/94b28a5ac4f5e616fec30329616b8bd748c02950)
- `make check` 的 987 项 Python 测试中，970 项通过、17 项跳过。14 项 C 检查全部通过。外接构建卷未挂载，完整游戏打包和实机游玩尚待验证。 [仓库测试入口](Makefile#L44)

## 2026-11-27 · 《时之笛》上游同步

- **VR。** 合入随手部动作判定的剑刃命中、双手瞄准、手腕状态面板、道具轮盘和舒适遮罩。ARM64 探针覆盖了运行时钩子和交互计算，头显实机验证待完成。 [上游 VR 改动](https://github.com/ly05010419/MacNativeGames/commit/9c2554bc7452aa6dad1e106fb2c79b4862fe7146)
- **水面与着色器。** 水面模拟在 60 FPS 以上仍执行子步，暂停时保持零步。着色器翻译子进程从空信号掩码和默认信号处理方式启动。 [水面 PR](https://github.com/ly05010419/MacNativeGames/pull/2400) · [信号 PR](https://github.com/ly05010419/MacNativeGames/pull/2384)
- **macOS 26 打包。** 《时之笛》运行时和管线资源工具固定以 26.0 为最低版本，打包时核对 Mach-O 版本和离线 libvpx 的 NEON 实现。Launcher 使用离线包中登记的依赖替换本机过期缓存。 [上游打包改动](https://github.com/ly05010419/MacNativeGames/commit/17416fee1a8ab3e74042fb15cbca765cda609d88)
- **路线录制。** 《时之笛》改用共享的手柄录制和回放代码，继续优先读取 `OOT_INPUT_*`，也支持上游的 `TOTK_INPUT_*` 别名。 [路线录制 PR](https://github.com/ly05010419/MacNativeGames/pull/2402)

[Issue #2](https://github.com/zplzmzmpl/MacNativeGames/issues/2) 同时命中了《动物森友会》的岛屿账户支持。相关账户分支和该分支所需的上游测试补丁不适用于本 fork。

### 本机版 Launcher 1.1.9

- 随附本次同步的源码、`oot-native` 和 `oot-pool-sources-list`，沿用现有 Launcher 界面和离线依赖包。Launcher 更新完成后，可按需从游戏卡片应用新运行时。 [本机 Launcher 构建方法](README.md#构建本机版-launcher)
- Python 回归共 1,026 项，含复测 1,009 项通过、17 项跳过，另有 14 项 C 检查通过。 [仓库测试入口](Makefile#L41)

## 2026-11-26 · GitHub 回归检查

- 只改 Markdown 的推送和 PR 跳过 macOS 回归。包含代码或其他文件改动时仍会触发，Actions 页面也可以手动运行全套检查。对同一分支和同一触发事件，新运行会取消已被替代的旧运行。 [触发配置](.github/workflows/tests.yml)
- 将 macOS 测试时限从 15 分钟延长至 30 分钟，日志逐项显示测试名称。APFS 数据包回归测试会解析比较双方的路径，消除 macOS 临时目录经 `/var` 或 `/private/var` 访问时产生的误报。 [调整提交](https://github.com/zplzmzmpl/MacNativeGames/commit/3c5143a6)

## 2026-11-26 · 本机版 Launcher 1.1.8

审查了上游 `7ef42f53…786ddc00` 范围内 Action 命中的 5 个提交。和《时之笛》运行时、Launcher 更新及离线发布相关的改动已移植到 fork。Issue #1 已回复并标记为已完成。 [上游比较](https://github.com/ly05010419/MacNativeGames/compare/7ef42f53bf62e4646919b599256b39a9ae3f23ad...786ddc00880cacad63d3bd45497544d7edc50045) · [审查与处理结果](https://github.com/zplzmzmpl/MacNativeGames/issues/1#issuecomment-7191416973)

### 渲染

- **Mesh 渲染通道分割。** 上游模式 2 让连续的 mesh 绘制共享一个通道，在 mesh 绘制和普通绘制切换时才分割。原实现提前标记通道，遇到附件切换等操作导致通道重开时，标记可能丢失。Fork 在实际编码时记录绘制类型，也处理了作为普通绘制提交的颜色和深度清除，以及切到 mesh 前的延迟绘制回放。模式 2 可通过 `OOT_MESH_PASS_SPLIT=2` 显式启用。M1/M2 的默认模式为 1，每次 mesh 绘制单独成通道，模式 2 的 M1/M2 实机验证待完成。 [Fork 提交 `64d44b5c`](https://github.com/zplzmzmpl/MacNativeGames/commit/64d44b5c) · [上游 PR #2324](https://github.com/ly05010419/MacNativeGames/pull/2324)
- **MetalFX 缩放缓存。** 缓存满时，如果两种输入配置在相邻帧交替使用，刚构建的缩放器可能在第一次使用前就被淘汰。现在淘汰时同时考虑条目入缓存和最近使用的时间，两种配置可以留在缓存里。一并移植了在真实 Metal 设备上交替使用两种配置的回归测试。 [Fork 提交 `512984c4`](https://github.com/zplzmzmpl/MacNativeGames/commit/512984c4) · [上游缓存修复](https://github.com/ly05010419/MacNativeGames/commit/91495f66e4338a5b26f887f9a1e2807184930af7)

### Launcher 与打包

- **外接卷和工作目录。** Launcher 更新、完整打包和「存储」页共用工作卷检查。已挂载的卷允许在原处重建工作目录及缺失的上层目录。卷未挂载时，即使挂载点下还有同名父目录或工作目录，也会提示重新挂载。「存储」页也会拒绝统计和清理该路径，避免把系统盘上的残留目录当成外接盘内容。命令行可以用 `--work <目录>` 指定可用路径。 [Fork 提交 `62cb886b`](https://github.com/zplzmzmpl/MacNativeGames/commit/62cb886b) · [上游工作目录修复](https://github.com/ly05010419/MacNativeGames/commit/3b0eae42f4924775056ccd74df35245ef13ef586)
- **离线依赖包发布校验。** `tools.deps.offline_pack check` 在 macOS 网络沙箱下重新启动校验，确认外部连接被系统拒绝后，才从空依赖缓存验证离线包。校验全部通过才写入与依赖清单哈希关联的记录。这个变更作用于发布校验，常规打包继续使用 Launcher 随附的离线依赖包。 [Fork 提交 `4ef637d3`](https://github.com/zplzmzmpl/MacNativeGames/commit/4ef637d3) · [上游离线校验改动](https://github.com/ly05010419/MacNativeGames/commit/8c5a54a4f3ebc3ea32cb7eba183294d613cef86f)

### 本机安装与验证

- **本机版 Launcher 1.1.8** 已替换 `/Applications/MNG Launcher.app` 中的 1.1.7。它使用原有 Launcher 界面和离线依赖包，嵌入 `5a81796c` 的源码快照，并从该快照重编 `oot-native` 和 `oot-pool-sources-list`。已核对应用签名、源码与离线包的 SHA-256，以及两个预编译程序的签名。 [README 构建方法](README.md#构建本机版-launcher) · [内置源码提交](https://github.com/zplzmzmpl/MacNativeGames/commit/5a81796cd32398e147b2b0b59ba53b7166b4dc1e)
- **Apple M5 本机回归。** Python 测试共 1,016 项，999 项通过，17 项跳过。`make check-c` 的 14 项测试通过，图形代码编译为 arm64 对象。另用通道状态测试重现并验证了通道重开场景，用 Launcher 测试覆盖了挂载卷、未挂载但留有目录、完整打包和存储页操作。 [仓库测试入口](Makefile#L41)
