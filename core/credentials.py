#!/usr/bin/env python3
"""把统一身份认证密码存进 macOS 钥匙串。

为什么不写文件：钥匙串条目由系统加密，只有本机、且只有在你登录的会话里能取到；
明文文件一旦被读到就彻底泄露。

用法：
    python3 core/credentials.py set      # 弹框输入并保存
    python3 core/credentials.py check    # 检查是否已保存
    python3 core/credentials.py clear    # 删除
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "probe"))

SERVICE = "bupt-ucloud"
CONFIG = Path.home() / "Library/Application Support/BuptTodo/config.json"
SESSION = Path.home() / ".config" / "bupt-ucloud/session.json"


def account() -> str | None:
    """当前使用者学号。优先级：config.json > 登录态里的用户名 > 环境变量。

    这样同一份程序可以给不同的人用，不必改代码。
    """
    if CONFIG.exists():
        try:
            value = (json.loads(CONFIG.read_text(encoding="utf-8")) or {}).get("account")
            if value and str(value).strip():
                return str(value).strip()
        except Exception:
            pass

    if SESSION.exists():
        try:
            name = (json.loads(SESSION.read_text(encoding="utf-8")) or {}).get("username")
            if name and str(name).strip():
                return str(name).strip()
        except Exception:
            pass

    env = os.environ.get("BUPT_USER", "").strip()
    return env or None


def save(user: str, password: str) -> None:
    try:
        # -A 表示不限制访问程序；否则采集器每次读取都会弹权限框
        subprocess.run(
            ["security", "add-generic-password", "-U", "-A",
             "-a", user, "-s", SERVICE, "-w", password],
            check=True, capture_output=True,
        )
    except subprocess.CalledProcessError as e:
        # 注意：异常对象会带上完整命令行（含密码），绝不能直接打印或抛出去
        err = (e.stderr or b"").decode(errors="replace").strip()[:160]
        raise RuntimeError(f"写入钥匙串失败（退出码 {e.returncode}）：{err}") from None


def load(user: str) -> str | None:
    out = subprocess.run(
        ["security", "find-generic-password", "-a", user, "-s", SERVICE, "-w"],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        return None
    return out.stdout.strip() or None


def clear(user: str) -> bool:
    out = subprocess.run(
        ["security", "delete-generic-password", "-a", user, "-s", SERVICE],
        capture_output=True, text=True,
    )
    return out.returncode == 0


def write_config(sid: str) -> None:
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps({"account": sid}, ensure_ascii=False, indent=2),
                      encoding="utf-8")


def main() -> int:
    from login import ask  # 复用系统对话框，避免密码进 shell 历史

    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"

    if cmd == "setup":
        # 首次配置：问学号 + 密码，写配置并进钥匙串
        sid = (sys.argv[2] if len(sys.argv) > 2 else "").strip()
        if not sid:
            sid = ask("请输入学号（统一身份认证账号）").strip()
        if not sid:
            print("学号为空，已取消")
            return 1
        pwd = ask("请输入统一身份认证密码（只保存到本机钥匙串）", hidden=True)
        if not pwd:
            print("密码为空，已取消")
            return 1
        try:
            save(sid, pwd)
        except RuntimeError as e:
            print(str(e))
            return 3
        write_config(sid)
        print(f"已配置：学号={sid}（密码已存入钥匙串，服务名 {SERVICE}）")
        return 0

    user = account()
    if not user:
        print("还没有配置学号，请先运行：python3 core/credentials.py setup")
        return 2

    if cmd == "set":
        existing = load(user)
        tip = "（已存在，将覆盖）" if existing else ""
        pwd = ask(f"统一身份认证密码{tip}", hidden=True)
        if not pwd:
            print("密码为空，已取消")
            return 1
        try:
            save(user, pwd)
        except RuntimeError as e:
            print(str(e))
            print("提示：若提示沙箱拦截，需要在非沙箱环境运行（终端里手动执行本命令即可）")
            return 3
        print(f"已保存到钥匙串：服务={SERVICE} 账号={user}")
        return 0

    if cmd == "check":
        print("已保存" if load(user) else "尚未保存")
        return 0

    if cmd == "clear":
        print("已删除" if clear(user) else "没有找到条目")
        return 0

    print(f"未知命令：{cmd}（可用 set / check / clear）")
    return 2


if __name__ == "__main__":
    sys.exit(main())
