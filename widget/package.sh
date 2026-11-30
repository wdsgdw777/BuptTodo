#!/bin/bash
# 打一个可以直接发给同学的分发包
#   ./widget/package.sh
# 产物：dist/BuptTodo-macOS.zip
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NAME="BuptTodo"
STAGE="$ROOT/dist/$NAME"
ZIP="$ROOT/dist/$NAME-macOS.zip"

echo "==> 编译通用版应用"
"$ROOT/widget/build.sh"

echo "==> 组装分发包"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$ROOT/widget/build/BuptTodo.app" "$STAGE/"
cp "$ROOT/widget/package/setup.sh"            "$STAGE/"
cp "$ROOT/widget/package/install.command"      "$STAGE/"
cp "$ROOT/widget/package/README.md"           "$STAGE/"
cp "$ROOT/widget/package/DEPLOY-FOR-AI.md"    "$STAGE/"
chmod +x "$STAGE/setup.sh" "$STAGE/install.command"

# 双保险：确认没有把本机数据或登录态打进去
for forbidden in "data" "session.json" "config.json"; do
  if find "$STAGE/BuptTodo.app/Contents/Resources/scripts" -name "$forbidden" | grep -q .; then
    echo "✗ 发现不该打包的内容：$forbidden"
    exit 1
  fi
done

echo "==> 压缩"
rm -f "$ZIP"
cd "$ROOT/dist"
ditto -c -k --norsrc --noextattr --keepParent "$NAME" "$ZIP"

echo
echo "完成：$ZIP"
echo "大小：$(du -h "$ZIP" | cut -f1)"
echo
echo "内含："
unzip -l "$ZIP" | sed -n '4,20p'
