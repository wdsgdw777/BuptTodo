#!/bin/bash
# 直接调用 swiftc 编译成 .app，不依赖 Xcode 工程文件。
# 用 ad-hoc 签名（-s -），本机运行足够，不需要 Apple 开发者账号。
#
# 用法：
#   ./widget/build.sh            只编译到 widget/build/
#   ./widget/build.sh --install  编译并安装到 /Applications
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/widget/Sources"
BUILD="$ROOT/widget/build"
APP="$BUILD/BuptTodo.app"
SDK="$(xcrun --sdk macosx --show-sdk-path)"
ICNS="$ROOT/widget/Assets/AppIcon.icns"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"

mkdir -p "$BUILD"

# 图标只在第一次生成，之后复用
if [ ! -f "$ICNS" ]; then
  echo "==> 生成图标"
  ICONSET="$BUILD/AppIcon.iconset"
  rm -rf "$ICONSET"
  swift "$ROOT/widget/make_icon.swift" "$ICONSET"
  mkdir -p "$(dirname "$ICNS")"
  iconutil -c icns "$ICONSET" -o "$ICNS"
  rm -rf "$ICONSET"
fi

echo "==> 清理"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

echo "==> 编译（arm64 + x86_64，合成通用二进制）"
for ARCH in arm64 x86_64; do
  swiftc \
    -O -swift-version 5 \
    -disable-sandbox \
    -target "${ARCH}-apple-macos12.0" \
    -sdk "$SDK" \
    -framework SwiftUI -framework AppKit \
    -o "$BUILD/BuptTodo-$ARCH" \
    "$SRC/main.swift"
done
lipo -create "$BUILD/BuptTodo-arm64" "$BUILD/BuptTodo-x86_64" \
     -output "$APP/Contents/MacOS/BuptTodo"
rm -f "$BUILD/BuptTodo-arm64" "$BUILD/BuptTodo-x86_64"

echo "==> 装配"
cp "$ROOT/widget/Resources/Info.plist" "$APP/Contents/Info.plist"
[ -f "$ICNS" ] && cp "$ICNS" "$APP/Contents/Resources/AppIcon.icns"

# Python 脚本一并塞进 app，分发给别人时只需要这一个 .app
mkdir -p "$APP/Contents/Resources/scripts"
cp -R "$ROOT/core"  "$APP/Contents/Resources/scripts/core"
cp -R "$ROOT/probe" "$APP/Contents/Resources/scripts/probe"
find "$APP/Contents/Resources/scripts" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

echo "==> 签名 (ad-hoc)"
codesign --force --sign - "$APP"

if [ "${1:-}" = "--install" ]; then
  echo "==> 安装到 /Applications"
  rm -rf "/Applications/BuptTodo.app"
  cp -R "$APP" "/Applications/BuptTodo.app"
  # 注册给 LaunchServices，这样 Spotlight 和启动台能找到
  "$LSREGISTER" -f "/Applications/BuptTodo.app" >/dev/null 2>&1 || true
  echo "    已安装: /Applications/BuptTodo.app"

  # 把 Python 逻辑也搬过去，应用不再依赖项目目录
  SUPPORT="$HOME/Library/Application Support/BuptTodo"
  echo "==> 同步脚本到 ~/Library/Application Support/BuptTodo"
  mkdir -p "$SUPPORT/data"
  rsync -a --delete "$ROOT/core/"  "$SUPPORT/core/"
  rsync -a --delete "$ROOT/probe/" "$SUPPORT/probe/"
  # 首次安装时迁移已有数据；之后不再覆盖，避免冲掉用户状态
  if [ ! -f "$SUPPORT/data/snapshot.json" ] && [ -f "$ROOT/data/snapshot.json" ]; then
    echo "    首次安装，迁移已有数据"
    rsync -a "$ROOT/data/" "$SUPPORT/data/"
  fi
fi

echo "==> 完成: $APP"
