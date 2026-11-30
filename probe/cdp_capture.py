#!/usr/bin/env python3
"""用 Chrome 调试协议抓取前端真实请求，找出「我的课程」和「待办」的接口。

思路：把已有 token 注入成 cookie，让前端自己带着它去请求，
我们只做旁观者记录 XHR。这样不依赖任何猜测。
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.request
from pathlib import Path

import websocket

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
PROFILE = "/tmp/cdp-bupt"
PORT = 9333
SESSION = Path.home() / ".config" / "bupt-ucloud" / "session.json"


def cdp_targets():
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=10) as r:
        return json.loads(r.read())


class CDP:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=30)
        self.id = 0

    def send(self, method, **params):
        self.id += 1
        self.ws.send(json.dumps({"id": self.id, "method": method, "params": params}))
        return self.id

    def pump(self, seconds):
        """收集事件，返回所有请求 URL。"""
        end = time.time() + seconds
        urls = []
        while time.time() < end:
            self.ws.settimeout(max(0.2, end - time.time()))
            try:
                msg = json.loads(self.ws.recv())
            except Exception:
                break
            if msg.get("method") == "Network.requestWillBeSent":
                req = msg["params"]["request"]
                urls.append((req["method"], req["url"]))
        return urls


def main() -> int:
    sess = json.loads(SESSION.read_text())
    token = sess["access_token"]

    subprocess.run(["pkill", "-f", f"remote-debugging-port={PORT}"],
                   capture_output=True)
    time.sleep(0.5)

    proc = subprocess.Popen([
        CHROME,
        f"--remote-debugging-port={PORT}",
        "--remote-allow-origins=*",
        f"--user-data-dir={PROFILE}",
        "--headless=new",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-gpu",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    for _ in range(40):
        try:
            targets = cdp_targets()
            if targets:
                break
        except Exception:
            time.sleep(0.25)
    else:
        print("Chrome 调试端口没起来")
        return 2

    page = next((t for t in targets if t["type"] == "page"), None)
    if not page:
        print("没有可用的页面目标")
        return 3

    cdp = CDP(page["webSocketDebuggerUrl"])
    cdp.send("Network.enable")
    cdp.send("Page.enable")

    print("[1/3] 注入登录 cookie（不先加载页面，避免被 401 踹回 CAS）...")
    import base64
    import urllib.parse

    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    claims = json.loads(base64.urlsafe_b64decode(payload))
    uid = claims["user_id"]

    def api_get(path):
        req = urllib.request.Request("https://apiucloud.bupt.edu.cn" + path)
        req.add_header("Authorization", "Bearer " + token)
        req.add_header("Blade-Auth", "bearer " + token)
        req.add_header("Tenant-Id", "000000")
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode()).get("data")

    role = (api_get("/ykt-basics/userroledomaindept/listByUserId") or [{}])[0]
    term = api_get("/ykt-site/base-term/current") or {}
    try:
        info = api_get("/ykt-basics/info") or {}
    except Exception:
        info = {}

    user_info = {"id": uid, "realName": claims.get("real_name", ""),
                 "userName": claims.get("user_name", "")}
    user_info.update({k: v for k, v in info.items() if k not in user_info})

    cookies = {
        "token": token,
        "user-info": json.dumps(user_info, ensure_ascii=False),
        "user-role": json.dumps(role, ensure_ascii=False),
        "current-term": json.dumps(term, ensure_ascii=False),
        "identity": f"{role.get('roleAliase', '')}:{role.get('deptName', '')}",
        "real_name": claims.get("real_name", ""),
        "loginId": str(claims.get("loginId") or claims.get("jti") or ""),
        "avatar": str(info.get("avatar", "")),
    }
    for name, value in cookies.items():
        cdp.send("Network.setCookie", name=name,
                 value=urllib.parse.quote(value, safe=""),
                 domain=".bupt.edu.cn", path="/", secure=True)
    cdp.pump(1)
    print(f"      已注入 {len(cookies)} 个 cookie（角色 {role.get('roleAliase')} / 学期 {term.get('termName')}）")

    print("[2/3] 打开「我的课程」 ...")
    cdp.send("Page.navigate",
             url="https://ucloud.bupt.edu.cn/uclass/index.html#/student/myCourse")
    urls = cdp.pump(18)

    print("[3/3] 抓到的业务请求：")
    seen = set()
    for method, url in urls:
        if "apiucloud" not in url:
            continue
        key = (method, url.split("?")[0])
        if key in seen:
            continue
        seen.add(key)
        print(f"  {method:5} {url[:190]}")

    if not seen:
        print("  （没抓到 API 请求）")
        cdp.send("Runtime.evaluate",
                 expression="location.href + ' | ' + document.title + ' | cookies: ' "
                            "+ document.cookie.slice(0,120)",
                 returnByValue=True)
        for _ in range(80):
            cdp.ws.settimeout(3)
            try:
                m = json.loads(cdp.ws.recv())
            except Exception:
                break
            if m.get("id") == cdp.id:
                print("  页面状态:", m.get("result", {}).get("result", {}).get("value"))
                break
        print(f"  共捕获 {len(urls)} 个请求，前 15 个：")
        for method, url in urls[:15]:
            print(f"    {method:5} {url[:150]}")

    cdp.ws.close()
    proc.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
