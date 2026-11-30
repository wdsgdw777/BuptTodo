#!/bin/bash
# 北邮待办 · 本机安装脚本
# 做四件事：装应用、铺运行目录、配置账号进钥匙串、首次同步
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
APP_SRC="$HERE/BuptTodo.app"
APP_DST="/Applications/BuptTodo.app"
SUPPORT="$HOME/Library/Application Support/BuptTodo"

echo "==============================================="
echo " 北邮待办 · 安装"
echo "==============================================="
echo

# --- 前置检查 ---------------------------------------------------------------
if [ ! -d "$APP_SRC" ]; then
  echo "✗ 找不到 BuptTodo.app，请确认它和本脚本在同一个文件夹里"
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "✗ 这台电脑还没有 python3"
  echo "  请先安装命令行工具：在终端运行  xcode-select --install"
  echo "  安装完成后重新双击本脚本"
  exit 1
fi

PY_VER="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)"
echo "· Python 版本：$PY_VER"
echo "· 系统版本：$(sw_vers -productVersion)"
echo

# --- 1. 安装应用 ------------------------------------------------------------
echo "[1/4] 安装应用到 /Applications"
if [ -w /Applications ]; then
  rm -rf "$APP_DST"
  cp -R "$APP_SRC" "$APP_DST"
else
  echo "      需要管理员权限写入 /Applications"
  sudo rm -rf "$APP_DST"
  sudo cp -R "$APP_SRC" "$APP_DST"
fi
# 从网络下载的文件会被打上隔离标记，清掉才能直接打开
xattr -dr com.apple.quarantine "$APP_DST" 2>/dev/null || true
echo "      完成"

# --- 2. 准备运行目录 --------------------------------------------------------
echo "[2/4] 准备运行目录"
mkdir -p "$SUPPORT/data"
rm -rf "$SUPPORT/core" "$SUPPORT/probe"
cp -R "$APP_DST/Contents/Resources/scripts/core" "$SUPPORT/core"
cp -R "$APP_DST/Contents/Resources/scripts/probe" "$SUPPORT/probe"
echo "      完成：$SUPPORT"

# --- 3. 配置账号 ------------------------------------------------------------
echo "[3/4] 配置账号（马上会弹两个窗口）"
echo "      第一个填学号，第二个填统一身份认证密码"
cd "$SUPPORT"
if ! python3 core/credentials.py setup; then
  echo
  echo "✗ 账号配置没有完成（可能点了取消）"
  echo "  可以稍后重新双击本脚本，或手动运行："
  echo "    cd \"$SUPPORT\" && python3 core/credentials.py setup"
  exit 1
fi

# --- 4. 首次同步 ------------------------------------------------------------
echo "[4/4] 第一次同步（约 5-10 秒）"
if python3 core/fetch.py; then
  echo "      同步成功"
else
  echo "      ⚠ 同步失败。不影响使用，打开应用后点右上角 ↻ 可重试"
fi

echo
echo "==============================================="
echo " 安装完成，正在启动"
echo "==============================================="
echo
echo "卡片会出现在屏幕右上角。"
echo "· 刷新：右上角 ↻ 按钮"
echo "· 装不下或想关掉：右键卡片空白处 → 退出 BuptTodo"
echo "· 以后重开：启动台 / 聚焦搜索 输入 BuptTodo"
echo

open "$APP_DST"
