#!/bin/bash
# 双击我即可安装（macOS 会把 .command 文件交给「终端」执行）
cd "$(dirname "$0")" || exit 1
bash ./setup.sh
echo
echo "按任意键关闭此窗口…"
read -r -n 1
