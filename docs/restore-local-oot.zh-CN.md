# 本机《时之笛》归档与恢复

归档日期：2026-12-30。此为本机离线恢复方案，不需要重新打包、联网下载或重新编译着色器。原始游戏安装数据、已准备好的 APFS 工作目录、可运行 App、运行时缓存、设置和 Launcher 备份均保存在外接硬盘 thinkplus。归档位于该盘游戏目录中的 `MNG-OoT-Work.sparsebundle`，请勿删除或单独移动它的 bands 文件。不要把游戏数据、存档或密钥提交到 Git。

## 想玩时

1. 接上 thinkplus，等待 Finder 显示硬盘。
2. 在终端运行：

   ```sh
   cd ~/workspace/git/MNG
   ./tools/restore-local-oot.sh
   ```

   脚本会挂载 APFS 工作镜像，检查归档和游戏签名，把运行数据与已打包 App 恢复到原位置，复核复制内容，在本机运行游戏自带的版本和文件自检，最后直接启动游戏。大型游戏首次启动时 macOS 还可能进行安全校验，请耐心等待。原始游戏仍在外接盘，恢复成功后游戏本体和运行时数据在本机。无需安装 Launcher。

## 其他用法

```sh
./tools/restore-local-oot.sh --check          # 只验证归档，不迁回
./tools/restore-local-oot.sh --no-launch      # 迁回游戏，不启动
./tools/restore-local-oot.sh --with-launcher  # 若要更新，还原 Launcher 和构建相关数据
```

如果外接盘改名或移动镜像，可以指定实际路径：

```sh
MNG_OOT_IMAGE="/Volumes/新盘名/实际路径/MNG-OoT-Work.sparsebundle" ./tools/restore-local-oot.sh
```

## 存档与安全

- 本机保存当前完整存档树及用户标识（`~/Library/Application Support/MacNativeGames/OcarinaOfTime/profile/save` 和 `users.txt`），包含所有存档槽；归档亦保留当日副本。
- 若本机已有存档目录，恢复不会覆盖或向其中混入归档的旧存档槽。如果本机确实没有存档目录，才从外接归档恢复。
- 游戏和 Launcher 如果已存在，脚本不会覆盖。正常退出后可重复运行；如签名校验失败、同名工作盘冲突或本机空间不足，脚本停止，而不会删除存档或归档。
- 游戏 App 本身携带游戏数据，工作盘的历史构建数据继续留在外接盘。游戏恢复后可以在退出游戏和 Launcher、等磁盘写入完成后卸载镜像并安全推出 thinkplus；后续需要更新游戏时重新挂载工作盘。
- 以后再次迁出前，应先归档最新本机存档、设置及游戏 App；不要简单覆盖这份旧快照。
- macOS/Metal 工具链或游戏运行环境大幅改变时，旧二进制和着色器可能需要重新验证或更新。这不是永久兼容保证。
