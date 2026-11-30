#!/usr/bin/env python3
"""用已保存的 token 探测教学云平台的待办相关接口。

策略：先验证 token 有效，再解码 JWT 看身份，然后按 BladeX 的服务/路由命名
猜测有限的候选端点，只打印「不是 404」的命中项。请求量刻意控制在几十个以内。
"""

from __future__ import annotations

import base64
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://apiucloud.bupt.edu.cn"
TENANT = "000000"
STORE = Path.home() / ".config" / "bupt-ucloud" / "session.json"


def load_token() -> str:
    if not STORE.exists():
        print(f"找不到 {STORE}，请先跑 probe/login.py", file=sys.stderr)
        sys.exit(2)
    return json.loads(STORE.read_text())["access_token"]


def call(token: str, path: str, method: str = "GET", body: dict | None = None,
         timeout: int = 15):
    url = f"{API}{path}"
    data = None
    if body is not None:
        data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Tenant-Id", TENANT)
    req.add_header("Blade-Auth", f"bearer {token}")
    if data is not None:
        req.add_header("Content-Type", "application/json;charset=UTF-8")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except Exception as e:
        return 0, repr(e)


def jwtd(token: str) -> None:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        info = json.loads(base64.urlsafe_b64decode(payload))
        print("=== JWT 载荷 ===")
        for k in ("user_name", "account", "real_name", "user_id", "role_name",
                  "tenant_id", "dept_id", "scope", "exp", "jti"):
            if k in info:
                print(f"  {k}: {info[k]}")
    except Exception as e:
        print(f"  (JWT 解码失败: {e})")


def brief(text: str, n: int = 260) -> str:
    text = " ".join(text.split())
    return text[:n]


VERIFY = "/ykt-basics/dept/tree"

COURSE_ENDPOINTS = [
    ("/ykt-site/portal/course-center/getCourseList", "POST"),
    ("/ykt-site/portal/course-center/getCourseList", "GET"),
    ("/ykt-site/base-course/list", "GET"),
]

TODO_CANDIDATES = [
    "/ykt-course/homework/page", "/ykt-course/task/page",
    "/ykt-course/todo/page", "/ykt-course/todo/list",
    "/ykt-teach/todo/page", "/ykt-teach/task/page",
    "/ykt-task/task/page", "/ykt-task/todo/page",
    "/ykt-homework/homework/page", "/ykt-homework/todo/page",
    "/ykt-basics/todo/page", "/ykt-basics/todo/list",
    "/ykt-user/todo/page", "/ykt-user/task/page",
    "/ykt-work/todo/page", "/ykt-site/todo/page",
    "/blade-portal/todo/page", "/blade-portal/home-page-info/todo",
]


def main() -> int:
    token = load_token()
    print(f"token 前缀: {token[:16]}...")
    jwtd(token)
    print()

    print("=== token 有效性 ===")
    code, body = call(token, VERIFY)
    print(f"[{code}] {VERIFY} -> {brief(body, 200)}")
    if code in (401, 403):
        print("token 已失效，请重新跑 probe/login.py")
        return 3
    print()

    print("=== 课程列表 ===")
    for path, method in COURSE_ENDPOINTS:
        body = {} if method == "POST" else None
        code, text = call(token, path, method, body)
        print(f"[{code}] {method} {path}")
        if code == 200:
            print(f"       {brief(text, 400)}")
            break
    print()

    print("=== 待办端点候选探测 ===")
    hits = []
    for path in TODO_CANDIDATES:
        code, text = call(token, path)
        if code != 404:
            print(f"[{code}] {path} -> {brief(text, 220)}")
            hits.append((code, path))
        time.sleep(0.25)
    if not hits:
        print("候选全部 404。需要从浏览器里抓一次真实请求来确定路径。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
