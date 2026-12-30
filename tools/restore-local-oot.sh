#!/bin/bash
# Local archival restore; never downloads, rebuilds, or overwrites existing saves.
set -euo pipefail
fail() { printf '错误：%s\n' "$*" >&2; exit 1; }
usage() {
    printf '%s\n' '用法：tools/restore-local-oot.sh [--check | --no-launch] [--with-launcher]' \
        '默认：迁回游戏、运行数据和设置，保留本机存档，然后启动。' \
        '--check：只检查外接盘、归档及游戏完整性，不迁回。' \
        '--no-launch：迁回但不启动。--with-launcher：额外迁回 MNG Launcher 和构建数据。' \
        '可用 MNG_OOT_IMAGE 指定改名或移动后的外接工作盘镜像。'
}
check=0; launch=1; with_launcher=0
while (($#)); do
    case "$1" in
        --check) check=1 ;;
        --no-launch) launch=0 ;;
        --with-launcher) with_launcher=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; fail "未知参数：$1" ;;
    esac
    shift
done
image="${MNG_OOT_IMAGE:-/Volumes/thinkplus/The Legend of Zelda Ocarina of Time/MNG-OoT-Work.sparsebundle}"
volume='/Volumes/MNG-OoT-Work'
archive="$volume/LocalInstall-2026-12-30"
game='The Legend of Zelda - Ocarina of Time.app'
launcher='MNG Launcher.app'
support="$HOME/Library/Application Support/MacNativeGames"
archsupport="$archive/Library/Application Support/MacNativeGames"
# Never use an unrelated volume with the same name.
mounted() {
    /usr/bin/hdiutil info | /usr/bin/awk -v want="$image" -v mount="$volume" '
        /^=+$/ { imageOK=0 }
        /^image-path[[:space:]]*:/ { sub(/^image-path[[:space:]]*:[[:space:]]*/, ""); imageOK=($0==want) }
        imageOK && $NF==mount { found=1 }
        END { exit !found }
    '
}
[[ -d "$image" ]] || fail "未找到外接镜像。插入 thinkplus，或设置 MNG_OOT_IMAGE。"
if ! mounted; then
    [[ ! -e "$volume" ]] || fail "存在同名挂载目录；请先确认并卸载它。"
    /usr/bin/hdiutil attach "$image" -nobrowse
fi
mounted || fail '无法确认工作盘是归档镜像；未恢复任何文件。'
[[ -f "$archive/.verified-2026-12-30" && -d "$archive/Applications/$game" ]] || fail '未发现完整已校验归档。'
[[ -d "$archsupport/OcarinaOfTime/profile/save" ]] || fail '归档缺少存档。'
validate_game() {
    local app="$1"
    [[ "$(/usr/libexec/PlistBuddy -c 'Print CFBundleIdentifier' "$app/Contents/Info.plist")" == org.macnativegames.oot ]] || fail "不是时之笛：$app"
    /usr/bin/codesign --verify --deep --strict "$app"
    [[ -r "$app/Contents/Helpers/GameData-oot.bundle/Contents/Resources/romfs.bin" ]] || fail "缺少游戏数据：$app"
    [[ -d "$app/Contents/Helpers/ShaderData-oot.bundle" && -d "$app/Contents/Helpers/Pipelines-oot.bundle" ]] || fail "缺少着色器或管线：$app"
    [[ "$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$app/Contents/Info.plist")" == 131072 ]] || fail "游戏版本不符：$app"
}
validate_game "$archive/Applications/$game"
if ((with_launcher)); then /usr/bin/codesign --verify --deep --strict "$archive/Applications/$launcher"; fi
if ((check)); then
    printf '归档验证通过：%s\n' "$archive"
    printf '本机存档：%s\n' "$support/OcarinaOfTime/profile/save"
    exit 0
fi
if /usr/bin/pgrep -x OcarinaOfTime >/dev/null || /usr/bin/pgrep -x 'MNG Launcher' >/dev/null; then
    fail '请先退出游戏及 Launcher。'
fi
# Install atomically from a temporary sibling. Existing applications are never replaced.
stage=''
cleanup() { if [[ -n "$stage" && -d "$stage" ]]; then /bin/rm -rf -- "$stage"; fi; }
trap cleanup EXIT
install_app() {
    local name="$1" dest="/Applications/$1"
    if [[ -e "$dest" ]]; then
        printf '已存在，保留：%s\n' "$dest"
        if [[ "$name" == "$game" ]]; then validate_game "$dest"; else /usr/bin/codesign --verify --deep --strict "$dest"; fi
        return
    fi
    stage="$(/usr/bin/mktemp -d /Applications/.mng-restore.XXXXXX)"
    /usr/bin/ditto --rsrc --extattr --acl "$archive/Applications/$name" "$stage/$name"
    # Check every regular-file body and directory entry against the archive.
    local difference
    difference="$(/usr/bin/rsync -rclpni --delete "$archive/Applications/$name/" "$stage/$name/")"
    [[ -z "$difference" ]] || fail "复制校验失败：$name"
    if [[ "$name" == "$game" ]]; then validate_game "$stage/$name"; else /usr/bin/codesign --verify --deep --strict "$stage/$name"; fi
    [[ ! -e "$dest" ]] || fail "目标在恢复期间已出现：$dest"
    /bin/mv "$stage/$name" "$dest"
    /bin/rmdir "$stage"; stage=''
}
# Preserve all existing local data, including entire save tree and user identity;
# do not reintroduce archived slots into a newer existing save tree.
mkdir -p "$support"
skip=(--exclude 'TOTK/game-slot/' --exclude 'Builder/')
if [[ -d "$support/OcarinaOfTime/profile/save" ]]; then
    skip+=(--exclude 'OcarinaOfTime/profile/save/')
    echo '保留本机当前整套存档，不覆盖、不合并旧槽位。'
fi
/usr/bin/rsync -a --ignore-existing "${skip[@]}" "$archsupport/" "$support/"
if [[ ! -e "$HOME/Library/Preferences/org.macnativegames.save-sync.plist" && -f "$archive/Library/Preferences/org.macnativegames.save-sync.plist" ]]; then
    /usr/bin/ditto "$archive/Library/Preferences/org.macnativegames.save-sync.plist" "$HOME/Library/Preferences/org.macnativegames.save-sync.plist"
fi
if ((with_launcher)); then
    mkdir -p "$support/Builder"
    /usr/bin/rsync -a --ignore-existing "$archsupport/Builder/" "$support/Builder/"
    for sub in Caches/MacNativeGames; do
        mkdir -p "$HOME/Library/$sub"
        /usr/bin/rsync -a --ignore-existing "$archive/Library/$sub/" "$HOME/Library/$sub/"
    done
    if [[ -f "$archive/Library/Preferences/org.macnativegames.launcher.plist" && ! -e "$HOME/Library/Preferences/org.macnativegames.launcher.plist" ]]; then
        /usr/bin/ditto "$archive/Library/Preferences/org.macnativegames.launcher.plist" "$HOME/Library/Preferences/org.macnativegames.launcher.plist"
    fi
    install_app "$launcher"
fi
install_app "$game"
# Executing from the external image would trigger an expensive duplicate first-launch scan.
"/Applications/$game/Contents/MacOS/OcarinaOfTime" --check
echo '游戏及运行数据已迁回，本机最新存档未覆盖。'
if ((launch)); then /usr/bin/open "/Applications/$game"; fi
