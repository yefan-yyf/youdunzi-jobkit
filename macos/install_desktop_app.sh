#!/bin/bash
# 重新生成 / 安装桌面启动入口（默认安装到当前用户的 Desktop）。
# 用法：./macos/install_desktop_app.sh [目标目录]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd -P)"
DEST="${1:-$HOME/Desktop}"
APP="$DEST/油墩子求职工作台.app"
SRC="$ROOT/macos/启动油墩子求职工作台.applescript"
ICON="$ROOT/macos/youdunzi.icns"
PB=/usr/libexec/PlistBuddy

if [ ! -f "$SRC" ] || [ ! -f "$ICON" ]; then
  echo "找不到打包素材：$ROOT/macos" >&2
  exit 1
fi
chmod +x "$ROOT/macos/start_jobkit.sh"
mkdir -p "$DEST"
rm -rf "$APP"
/usr/bin/osacompile -o "$APP" "$SRC"
cp "$ICON" "$APP/Contents/Resources/youdunzi.icns"
cp "$ROOT/macos/start_jobkit.sh" "$APP/Contents/Resources/start_jobkit.sh"
chmod +x "$APP/Contents/Resources/start_jobkit.sh"
printf '%s\n' "$ROOT" > "$APP/Contents/Resources/project-root.txt"
# 用我们自己的 icns，避免落到 osacompile 默认的 AppleScript 图标。
"$PB" -c "Set :CFBundleIconFile youdunzi.icns" "$APP/Contents/Info.plist"
"$PB" -c "Delete :CFBundleIconName" "$APP/Contents/Info.plist" >/dev/null 2>&1 || true
"$PB" -c "Set :CFBundleName 油墩子求职工作台" "$APP/Contents/Info.plist"
"$PB" -c "Add :CFBundleDisplayName string 油墩子求职工作台" "$APP/Contents/Info.plist" 2>/dev/null \
  || "$PB" -c "Set :CFBundleDisplayName 油墩子求职工作台" "$APP/Contents/Info.plist"
"$PB" -c "Add :CFBundleIdentifier string local.youdunzi.jobkit.launcher" "$APP/Contents/Info.plist" 2>/dev/null \
  || "$PB" -c "Set :CFBundleIdentifier local.youdunzi.jobkit.launcher" "$APP/Contents/Info.plist"
if [ -x /usr/bin/codesign ]; then
  /usr/bin/codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
fi
/usr/bin/touch "$APP"
echo "已安装：$APP"
