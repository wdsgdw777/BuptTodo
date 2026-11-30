#!/usr/bin/env python3
"""拉取教学云平台待办，写入 data/platform.json。

数据来源（学生视角）：
  /ykt-site/work/student/list          作业，POST，截止时间字段最完整
  /ykt-activity/survey/page/todo       问卷待办，GET
  /ykt-site/examination/list-stu       测验/考试，GET

只写 platform.json，绝不碰 manual.json；完成状态由 overrides.json 维护。

用法：
    python3 core/fetch.py           # 拉一次
    python3 core/fetch.py --raw     # 同时把原始响应存到 data/raw/ 便于排查
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "probe"))
sys.path.insert(0, str(ROOT / "core"))

# 从 GUI 拉起时用的可能是 python.org 版解释器，它不读 macOS 系统根证书，
# 会报 unable to get local issuer certificate。显式指向系统自带的 CA 包。
if not os.environ.get("SSL_CERT_FILE") and os.path.exists("/etc/ssl/cert.pem"):
    os.environ["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"

API = "https://apiucloud.bupt.edu.cn"
TENANT = "000000"
TZ = timezone(timedelta(hours=8))
SESSION = Path.home() / ".config" / "bupt-ucloud" / "session.json"
DATA = ROOT / "data"
PLATFORM = DATA / "platform.json"
RAW = DATA / "raw"
# 平台把课程上下文存在 cookie "site-id" 里（点课程时先写 cookie 再跳转），
# 外部链接设不了浏览器 cookie，所以带 ?siteId= 的深链会报「没有权限访问」。
# 退而求其次：直接到「我的课程」，用户再点进具体课程。
COURSE_SPACE = "https://ucloud.bupt.edu.cn/uclass/index.html#/student/myCourse"


class Expired(Exception):
    pass


def load_session() -> dict:
    if not SESSION.exists():
        raise Expired("没有 session，请先跑 probe/cas_login.py")
    sess = json.loads(SESSION.read_text())
    exp = jwt_claim(sess["access_token"]).get("exp")
    # 留 5 分钟余量，避免跑到一半过期
    if exp and time.time() > exp - 300:
        raise Expired("token 即将过期")
    return sess


def jwt_claim(token: str) -> dict:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    return json.loads(base64.urlsafe_b64decode(payload))


def api(sess: dict, path: str, method: str = "GET",
        params: dict | None = None, body: dict | None = None):
    url = API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(url, data=data, method=method)
    tok = sess["access_token"]
    # Blade-Auth 必须有，只带 Authorization 会被判 401
    req.add_header("Authorization", f"Bearer {tok}")
    req.add_header("Blade-Auth", f"bearer {tok}")
    req.add_header("Tenant-Id", TENANT)
    if data is not None:
        req.add_header("Content-Type", "application/json;charset=UTF-8")
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise Expired("接口返回 401")
        return e.code, {"_raw": e.read().decode(errors="replace")[:400]}
    except Exception as e:
        return 0, {"_raw": repr(e)}


def normalize_due(value) -> str | None:
    """平台的时间格式不统一，尽量归一成带时区的 ISO。"""
    if not value:
        return None
    if isinstance(value, (int, float)):
        ts = value / 1000 if value > 1e11 else value
        return datetime.fromtimestamp(ts, TZ).isoformat()
    text = str(value).strip().replace("/", "-")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(text[:len(datetime.now().strftime(fmt))], fmt)
        except ValueError:
            continue
        if "%H" not in fmt:
            dt = dt.replace(hour=23, minute=59)
        return dt.replace(tzinfo=TZ).isoformat()
    return None


DUE_KEYS = ("assignmentEndTime", "endTime", "deadline", "deadLine", "endDate",
            "dueTime", "submitEndTime", "expireTime", "closeTime", "finishTime")
TITLE_KEYS = ("assignmentTitle", "title", "name", "workName", "surveyName", "examName")


def pick(row: dict, keys, default=None):
    for k in keys:
        if row.get(k) not in (None, ""):
            return row[k]
    return default


def my_sites(sess: dict, uid: str) -> list[dict]:
    """我当前学期的课程站点。

    siteRoleCode=2 是学生；1 是教师，返回空。
    这是主页下拉框「我的课程」用的接口，按用户过滤。
    """
    code, resp = api(sess, "/ykt-site/site/list/teacher/current", "GET",
                     params={"userId": uid, "siteRoleCode": 2,
                             "current": 1, "size": 100})
    if code != 200:
        raise RuntimeError(f"课程列表失败 HTTP {code}: {str(resp)[:200]}")
    return (resp.get("data") or {}).get("records") or []


def collect_assignment(sess, site: dict, uid: str) -> list[dict]:
    # site["id"] 就是 siteId；课程记录里没有 siteId 字段
    site_id = site.get("siteId") or site.get("id")
    body = {
        "siteId": site_id,
        "userId": uid,
        "keyword": "",
        "current": 1,
        "size": 100,
        "studentAssignmentStatus": None,
        "status": None,
        "sortColumn": None,
        "sortType": None,
    }
    code, resp = api(sess, "/ykt-site/work/student/list", "POST", body=body)
    records = (resp.get("data") or {}).get("records") or []
    out = []
    for r in records:
        aid = pick(r, ("id", "assignmentId"))
        # submitTime 有值就是交了；这是最可靠的判据，比 status 数字码稳
        submitted = bool(pick(r, ("submitTime",)))
        out.append({
            "id": f"platform-work-{aid}",
            "source": "platform",
            "type": "assignment",
            "title": pick(r, TITLE_KEYS, "(未命名作业)"),
            "course": site.get("siteName"),
            "chapter": pick(r, ("chapterName",)),
            "due": normalize_due(pick(r, DUE_KEYS)),
            "submitted": submitted,
            "overdue_flag": bool(r.get("isOverTime")),
            "url": COURSE_SPACE,
        })
    return out


def collect_survey(sess, site: dict, uid: str) -> list[dict]:
    site_id = site.get("siteId") or site.get("id")
    code, resp = api(sess, "/ykt-activity/survey/page/todo", "GET",
                     params={"level": 0, "userId": uid, "current": 1,
                             "siteId": site_id, "size": 50})
    records = (resp.get("data") or {}).get("records") or []
    out = []
    for r in records:
        out.append({
            "id": f"platform-survey-{pick(r, ('id', 'surveyId'))}",
            "source": "platform",
            "type": "survey",
            "title": pick(r, TITLE_KEYS, "(未命名问卷)"),
            "course": site.get("siteName"),
            "due": normalize_due(pick(r, DUE_KEYS)),
            "submitted": False,
            "url": COURSE_SPACE,
        })
    return out


def fetch(raw: bool = False) -> dict:
    sess = load_session()
    uid = jwt_claim(sess["access_token"])["user_id"]

    sites = my_sites(sess, uid)
    if not sites:
        raise RuntimeError("课程列表为空，可能是学期切换或账号角色变化")

    items: list[dict] = []
    stats = []
    for site in sites:
        got = []
        for fn in (collect_assignment, collect_survey):
            try:
                got.extend(fn(sess, site, uid))
            except Expired:
                raise
            except Exception as e:
                stats.append((site.get("siteName"), fn.__name__, f"出错 {e}"))
        items.extend(got)
        stats.append((site.get("siteName"), "合计", len(got)))

    if raw:
        RAW.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(TZ).strftime("%Y%m%d-%H%M%S")
        (RAW / f"fetch-{stamp}.json").write_text(
            json.dumps({"sites": sites, "items": items}, ensure_ascii=False, indent=2))

    seen, uniq = set(), []
    for it in items:
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        uniq.append(it)

    DATA.mkdir(parents=True, exist_ok=True)
    tmp = PLATFORM.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({
        "fetched_at": datetime.now(TZ).isoformat(),
        "user": jwt_claim(sess["access_token"]).get("real_name"),
        "courses": len(sites),
        "items": uniq,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PLATFORM)

    try:
        import store as store_mod
        store_mod.merge()
    except Exception as e:
        stats.append(("合并快照", "merge", f"失败：{e}"))

    # 通知抓取失败不阻断整个刷新：作业是主功能，通知是锦上添花
    try:
        import portal
        data = portal.collect()
        stats.append(("校内通知", "portal", f"筛出 {len(data['items'])} 条"))
    except Exception as e:
        stats.append(("校内通知", "portal", f"失败：{e}"))

    return {"courses": len(sites), "items": len(uniq), "stats": stats}


def auto_relogin() -> bool:
    """token 过期时，用钥匙串里的密码静默重登一次。"""
    from credentials import account, load as load_password

    user = account()
    if not user:
        return False

    pwd = load_password(user)
    if not pwd:
        return False

    os.environ["BUPT_USER"] = user
    os.environ["BUPT_PASS"] = pwd
    os.environ["BUPT_PASS_VISIBLE"] = ""  # 走非交互分支，不弹框
    try:
        import cas_login
        return cas_login.main() == 0
    except Exception as e:
        print(f"  自动登录出错：{e}")
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", action="store_true", help="保存原始响应")
    args = ap.parse_args()
    try:
        r = fetch(raw=args.raw)
    except Expired as e:
        print(f"[登录态过期] {e}")
        print("尝试用钥匙串里的密码自动重新登录 ...")
        if not auto_relogin():
            print("自动登录失败。请先执行一次：")
            print("    python3 core/credentials.py set")
            return 3
        print("重新登录成功，继续抓取 ...")
        try:
            r = fetch(raw=args.raw)
        except Exception as e2:
            print(f"[失败] {e2}")
            return 4
    except Exception as e:
        print(f"[失败] {e}")
        return 4

    print(f"课程 {r['courses']} 门，抓到待办 {r['items']} 条")
    for name, what, n in r["stats"]:
        if what == "合计" and n == 0:
            continue
        print(f"  {(name or '')[:18]:20} {what:18} {n}")
    print(f"已写入 {PLATFORM}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
