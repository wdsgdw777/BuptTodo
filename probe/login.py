#!/usr/bin/env python3
"""北邮教学云平台登录探测。

只做一件事：用 OAuth 密码模式换取 token，存到本地。
账号密码通过系统原生对话框输入（隐藏显示），不落盘、不回显。
故意不做密码重试：平台有失败次数计数，错太多次会锁账号。
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# python.org 版解释器不读系统根证书，显式指向系统 CA 包
if not os.environ.get("SSL_CERT_FILE") and os.path.exists("/etc/ssl/cert.pem"):
    os.environ["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"

API = "https://apiucloud.bupt.edu.cn"
TOKEN_PATH = "ykt-basics/oauth/token"
# 前端硬编码的客户端凭据 portal:portal_secret
CLIENT = "portal:portal_secret"
TENANT = "000000"
STORE = Path.home() / ".config" / "bupt-ucloud" / "session.json"


def ask(prompt: str, hidden: bool) -> str:
    """用原生对话框取输入，避免密码进入 shell 历史或进程参数。"""
    hint = "隐藏输入" if hidden else "请输入"
    script = (
        'display dialog "{p}" default answer "" with title "教学云平台登录" '
        'buttons {{"取消","确定"}} default button "确定" '
        "with icon note{extra}".format(
            p=f"{hint}：{prompt}",
            extra=" with hidden answer" if hidden else "",
        )
    )
    try:
        out = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=300,
        )
        if out.returncode != 0:
            print("已取消。", file=sys.stderr)
            sys.exit(1)
        # 返回形如: button returned:确定, text returned:xxxx
        return out.stdout.split("text returned:", 1)[1].strip()
    except (FileNotFoundError, IndexError):
        import getpass
        val = getpass.getpass(prompt + ": ") if hidden else input(prompt + ": ")
        return val.strip()


def basic() -> str:
    return base64.b64encode(CLIENT.encode()).decode()


def request_token(username: str, password: str, scope: str = "all"):
    # scope=all 来自平台登录页源码 formLabelAlign 的默认值，别改
    params = {
        "grant_type": "password",
        "username": username,
        "password": password,
        "scope": scope,
    }
    url = f"{API}/{TOKEN_PATH}?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, method="POST", data=b"")
    req.add_header("Authorization", "Basic " + basic())
    req.add_header("Tenant-Id", TENANT)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(body)
        except json.JSONDecodeError:
            return e.code, {"raw": body[:300]}
    except Exception as e:  # 网络层
        return 0, {"raw": repr(e)}


def main() -> int:
    user = os.environ.get("BUPT_USER") or ask("工号 / 学号", hidden=False)
    # BUPT_PASS_VISIBLE=1 时明文显示，便于核对是否打错；默认遮蔽
    show = bool(os.environ.get("BUPT_PASS_VISIBLE"))
    pwd = os.environ.get("BUPT_PASS") or ask("密码", hidden=not show)
    if not user or not pwd:
        print("账号或密码为空，退出。", file=sys.stderr)
        return 2

    print(f"正在登录 {user} ...")
    status, data = request_token(user, pwd)

    # 绝不拿同一组凭据反复试：密码错一次就停，避免触发账号锁定
    if status != 200:
        desc = data.get("error_description") or data.get("message") or data.get("raw", "")
        if data.get("error") == "invalid_grant":
            print(f"[失败] {desc}")
            print("凭据未通过。平台有失败计数，已停止，请核对后再跑一次。")
            return 3
        print(f"[失败] HTTP {status}: {desc}")
        return 4

    if status != 200 or not (data.get("access_token") or data.get("accessToken")):
        print(f"[失败] HTTP {status}: {json.dumps(data, ensure_ascii=False)[:400]}")
        return 4

    token = data.get("access_token") or data.get("accessToken")
    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps({
        "username": user,
        "access_token": token,
        "refresh_token": data.get("refresh_token"),
        "expires_in": data.get("expires_in"),
        "scope": data.get("scope"),
        "tenant": TENANT,
    }, ensure_ascii=False, indent=2))
    os.chmod(STORE, 0o600)

    print("[成功] 已拿到 token")
    print(f"  token 前缀: {token[:16]}...")
    print(f"  有效期: {data.get('expires_in')} 秒")
    print(f"  存放位置: {STORE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
