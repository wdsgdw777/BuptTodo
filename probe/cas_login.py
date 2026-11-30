#!/usr/bin/env python3
"""走 CAS 单点登录拿 token。

为什么不用密码模式：平台自己的 oauth/token 密码模式对二级门户账号无效
（已实测三次被拒），而学生日常用的是统一身份认证。

流程：
  1. GET  CAS 登录页，取 execution 和 JSESSIONID
  2. POST 账号密码，拿到 302 里的 ticket
  3. 用 ticket 换 token：oauth/token?grant_type=third&ticket=...

CAS 的失败也有计数，所以凭据错一次就停，不重试。
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# python.org 版解释器不读系统根证书，显式指向系统 CA 包
if not os.environ.get("SSL_CERT_FILE") and os.path.exists("/etc/ssl/cert.pem"):
    os.environ["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"

from login import API, STORE, TENANT, ask, basic  # noqa: E402

CAS = "https://auth.bupt.edu.cn/authserver/login"
SERVICE = "https://ucloud.bupt.edu.cn"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """不自动跟随 302，我们要从 Location 里取 ticket。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def build_opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar), NoRedirect()
    ), jar


def fetch_execution(opener, login_url: str) -> str:
    req = urllib.request.Request(login_url)
    req.add_header("User-Agent", UA)
    with opener.open(req, timeout=25) as r:
        html = r.read().decode("utf-8", errors="replace")
    # execution 是 CAS 的会话令牌，每次登录都不同
    key = 'name="execution" value="'
    i = html.find(key)
    if i < 0:
        raise RuntimeError("登录页里找不到 execution 字段，页面结构可能变了")
    start = i + len(key)
    return html[start:html.index('"', start)]


def cas_error(html: str) -> str | None:
    """从 CAS 返回的页面里挖出错误提示。"""
    for marker in ("authError", "alert-danger", "errors"):
        if marker in html:
            break
    import re
    m = re.search(r'id="msg"[^>]*>([^<]{2,120})<', html)
    if m:
        return m.group(1).strip()
    m = re.search(r'class="[^"]*errors[^"]*"[^>]*>([^<]{2,120})<', html)
    if m:
        return m.group(1).strip()
    for kw in ("有误", "错误", "锁定", "禁用", "过期"):
        i = html.find(kw)
        if i > 0:
            seg = re.sub(r"<[^>]+>", "", html[max(0, i - 60):i + 40])
            return " ".join(seg.split())
    return None


def main() -> int:
    show = bool(os.environ.get("BUPT_PASS_VISIBLE"))
    user = os.environ.get("BUPT_USER") or ask("学号 / 工号", hidden=False)
    pwd = os.environ.get("BUPT_PASS") or ask("统一身份认证密码", hidden=not show)
    if not user or not pwd:
        print("账号或密码为空", file=sys.stderr)
        return 2

    login_url = CAS + "?" + urllib.parse.urlencode({"service": SERVICE})
    opener, jar = build_opener()

    print("[1/3] 获取 CAS 登录页 ...")
    try:
        execution = fetch_execution(opener, login_url)
    except Exception as e:
        print(f"  失败：{e}")
        return 3
    print(f"  execution 已取到（{len(execution)} 字符）")

    form = {
        "username": user,
        "password": pwd,
        "submit": "LOGIN",
        "type": "username_password",
        "execution": execution,
        "_eventId": "submit",
    }
    data = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(login_url, data=data, method="POST")
    req.add_header("User-Agent", UA)
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("Referer", login_url)

    print("[2/3] 提交凭据 ...")
    ticket = None
    try:
        with opener.open(req, timeout=25) as r:
            html = r.read().decode("utf-8", errors="replace")
            print(f"  意外：没有跳转（HTTP {r.status}）")
            err = cas_error(html)
            if err:
                print(f"  CAS 提示：{err}")
            return 4
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307):
            location = e.headers.get("Location", "")
            q = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)
            t = q.get("ticket", [""])[0]
            if t:
                ticket = t.split("#")[0]
                print(f"  ticket 已取到：{ticket[:22]}...")
            else:
                print(f"  跳转了但没有 ticket：{location[:160]}")
        else:
            body = e.read().decode("utf-8", errors="replace")
            err = cas_error(body)
            print(f"  HTTP {e.code}：{err or body[:160]}")
            return 5

    if not ticket:
        print("没拿到 ticket，登录未成功。若提示密码错误请核对后再跑，别反复试。")
        return 6

    print("[3/3] 用 ticket 换平台 token ...")
    url = (f"{API}/ykt-basics/oauth/token?"
           + urllib.parse.urlencode({"grant_type": "third", "ticket": ticket}))
    req = urllib.request.Request(url, data=b"", method="POST")
    req.add_header("Authorization", "Basic " + basic())
    req.add_header("Tenant-Id", TENANT)
    req.add_header("User-Agent", UA)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            payload = json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        print(f"  失败 HTTP {e.code}：{e.read().decode(errors='replace')[:240]}")
        return 7

    token = payload.get("access_token") or payload.get("accessToken")
    if not token:
        print(f"  没有 token：{json.dumps(payload, ensure_ascii=False)[:240]}")
        return 8

    STORE.parent.mkdir(parents=True, exist_ok=True)
    STORE.write_text(json.dumps({
        "username": user,
        "access_token": token,
        "refresh_token": payload.get("refresh_token"),
        "expires_in": payload.get("expires_in"),
        "scope": payload.get("scope"),
        "tenant": TENANT,
        "via": "cas",
    }, ensure_ascii=False, indent=2))
    os.chmod(STORE, 0o600)

    print(f"  成功，有效期 {payload.get('expires_in')} 秒")
    print(f"  token 已保存到 {STORE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
