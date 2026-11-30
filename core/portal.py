#!/usr/bin/env python3
"""抓取信息门户的通知公告，并按「值不值得看」打分。

为什么单独一个模块：
  通知和作业是两条完全不同的链路——作业走教学云平台的 token，
  通知走信息门户的 CAS 会话。混在一起以后不好排查。

流程：
  1. 用统一身份认证登录 my.bupt.edu.cn（复用钥匙串里的密码）
  2. 抓学生通知栏目列表（wbtreeid=1541）
  3. 解析标题 / 链接 / 日期，按日期和关键词打分
  4. 结果写 data/notices.json，由 store.merge 带进快照

如果配置了 LLM（config.json 里的 llm 段），会额外生成一句话摘要；
没配置就走纯规则，不联网调用任何模型。
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "probe"))

if not os.environ.get("SSL_CERT_FILE") and os.path.exists("/etc/ssl/cert.pem"):
    os.environ["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
NOTICES = DATA / "notices.json"
CONFIG = Path.home() / "Library/Application Support/BuptTodo/config.json"

PORTAL = "http://my.bupt.edu.cn"
NOTICE_PAGE = f"{PORTAL}/xs_index.jsp?urltype=tree.TreeTempUrl&wbtreeid=1541"
TZ = timezone(timedelta(hours=8))
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 关键词权重：分数越高越可能和「我要做什么」相关
KEYWORDS: list[tuple[str, int, str]] = [
    ("选课", 10, "选课"), ("退课", 10, "选课"), ("补选", 10, "选课"),
    ("考试", 10, "考试"), ("补考", 10, "考试"), ("重修", 9, "考试"),
    ("四六级", 10, "考试"), ("缓考", 10, "考试"), ("监考", 6, "考试"),
    ("报名", 8, "报名"), ("竞赛", 8, "竞赛"), ("大赛", 8, "竞赛"),
    ("评教", 8, "评教"), ("成绩", 7, "成绩"), ("绩点", 7, "成绩"),
    ("奖学金", 8, "奖助"), ("助学金", 8, "奖助"), ("评奖", 8, "奖助"),
    ("毕业", 7, "学业"), ("学位", 7, "学业"), ("推免", 9, "学业"),
    ("实习", 6, "就业"), ("招聘", 6, "就业"), ("宣讲", 5, "就业"),
    ("停水", 6, "生活"), ("停电", 6, "生活"), ("封闭", 6, "生活"),
    ("食堂", 5, "生活"), ("宿舍", 5, "生活"), ("校历", 6, "学业"),
    ("放假", 8, "校历"), ("假期", 7, "校历"), ("调课", 9, "教学"),
    ("讲座", 4, "讲座"), ("讲坛", 4, "讲座"), ("大讲堂", 4, "讲座"),
    ("创新创业", 5, "竞赛"), ("实践", 4, "学业"),
]

# 明显是行政/科研口径的通知，对学生价值低
NOISE = ["申报指南", "招标", "采购", "公开招聘", "中层干部", "任免", "党委",
         "工会", "离退休", "招标公告", "中标", "征求意见稿", "重大专项",
         "项目申报", "自然科学基金", "课题", "科研", "申报"]

# 明确面向学生的加分项
STUDENT = ["本科生", "研究生", "学生", "在校生", "毕业生", "寒假", "暑假",
           "研学", "选课", "考试"]


def _config() -> dict:
    if CONFIG.exists():
        try:
            return json.loads(CONFIG.read_text(encoding="utf-8")) or {}
        except Exception:
            return {}
    return {}


def _credentials() -> tuple[str, str] | None:
    from credentials import account, load
    user = account()
    if not user:
        return None
    pwd = load(user)
    if not pwd:
        return None
    return user, pwd


class PortalError(RuntimeError):
    pass


def login(user: str, pwd: str) -> urllib.request.OpenerDirector:
    """走统一身份认证拿到门户会话。失败抛 PortalError。"""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    req = urllib.request.Request(PORTAL + "/", headers={"User-Agent": UA})
    with opener.open(req, timeout=25) as r:
        html = r.read().decode("utf-8", errors="replace")
        login_url = r.geturl()

    m = re.search(r'name="execution"\s+value="([^"]+)"', html)
    if not m:
        raise PortalError("登录页结构变化，找不到 execution")

    form = {
        "username": user, "password": pwd, "submit": "LOGIN",
        "type": "username_password", "execution": m.group(1), "_eventId": "submit",
    }
    req = urllib.request.Request(
        login_url,
        data=urllib.parse.urlencode(form).encode(),
        method="POST",
        headers={"User-Agent": UA,
                 "Content-Type": "application/x-www-form-urlencoded",
                 "Referer": login_url},
    )
    try:
        with opener.open(req, timeout=25) as r:
            r.read()
            landed = r.geturl()
    except urllib.error.HTTPError as e:
        raise PortalError(f"登录失败 HTTP {e.code}") from None

    if "authserver" in landed:
        raise PortalError("登录未通过，请检查学号密码")
    return opener


ENTRY = re.compile(
    # 标题必须是不含标签的纯文本，否则非贪婪匹配会一路吃到下一条的 <span>
    r'<a[^>]+href="(xntz?_content\.jsp[^"]*)"[^>]*>\s*([^<>]{4,120}?)\s*<span>\s*'
    r'(\d{4}-\d{1,2}-\d{1,2})\s*</span>',
    re.S,
)


def parse_list(html: str) -> list[dict]:
    """从列表页解析出条目。结构是 dd > a > 标题 + <span>日期</span>。"""
    rows: list[dict] = []
    seen: set[str] = set()
    for href, raw_title, date in ENTRY.findall(html):
        title = re.sub(r"<[^>]+>", "", raw_title)
        title = " ".join(title.split())
        if not title or len(title) < 4:
            continue
        if title in seen:
            continue
        seen.add(title)
        url = href if href.startswith("http") else f"{PORTAL}/{href}"
        rows.append({"title": title, "url": url, "date": date})
    return rows


def score(item: dict, today: datetime) -> tuple[int, str]:
    """返回（分数, 标签）。标签用于界面上显示分类。"""
    title = item["title"]
    total = 0
    tag = "综合"
    for word, weight, label in KEYWORDS:
        if word in title:
            total += weight
            if label != "综合" and tag == "综合":
                tag = label
    for word in NOISE:
        if word in title:
            total -= 12
            tag = "行政"
            break
    else:
        # 明确写了面向学生，加分；行政类就不用了
        if any(w in title for w in STUDENT):
            total += 3

    try:
        d = datetime.strptime(item["date"], "%Y-%m-%d").replace(tzinfo=TZ)
        age_days = (today - d).total_seconds() / 86400
        if age_days <= 1:
            total += 4
        elif age_days <= 3:
            total += 2
        elif age_days > 10:
            total -= 4
        item["age_days"] = round(age_days, 1)
    except Exception:
        item["age_days"] = None

    return total, tag


def _reason(item: dict) -> str:
    """给一条通知生成「为什么值得看」的一句话。

    这是规则版；配置了 LLM 时会用模型生成的摘要覆盖。
    """
    age = item.get("age_days")
    if age is None:
        when = ""
    elif age < 1:
        when = "今天"
    elif age < 2:
        when = "昨天"
    else:
        when = f"{int(age)} 天前"

    tag = item.get("tag", "综合")
    base = {
        "选课": "涉及选课，错过会影响学期安排",
        "考试": "考试相关，注意时间节点",
        "报名": "需要主动报名，别错过截止",
        "竞赛": "竞赛机会，可考虑参加",
        "评教": "评教任务，通常有截止时间",
        "就业": "就业/实习相关",
        "学业": "学业安排相关",
        "生活": "校园生活安排，可能影响出行",
        "校历": "校历与假期安排",
        "教学": "教学安排调整",
        "讲座": "讲座活动，看兴趣",
        "奖助": "奖助学金相关",
        "成绩": "成绩相关",
        "行政": "行政事务，多半与你无关",
    }.get(tag, "校内通知")

    return f"{base}，{when}发布" if when else base


def collect(days: int = 10) -> dict:
    """抓取并筛选。返回可以直接落盘的 dict。"""
    cred = _credentials()
    if not cred:
        raise PortalError("还没有配置学号密码，无法登录信息门户")

    opener = login(*cred)
    req = urllib.request.Request(
        NOTICE_PAGE, headers={"User-Agent": UA, "Referer": PORTAL + "/"})
    with opener.open(req, timeout=25) as r:
        html = r.read().decode("utf-8", errors="replace")

    rows = parse_list(html)
    if not rows:
        raise PortalError("页面已取到但没解析出条目，门户结构可能变了")

    now = datetime.now(TZ)
    keep: list[dict] = []
    for item in rows:
        s, tag = score(item, now)
        age = item.get("age_days")
        if age is not None and age > days:
            continue
        item["score"] = s
        item["tag"] = tag
        item["reason"] = _reason(item)
        keep.append(item)

    keep.sort(key=lambda x: (x["score"], x.get("age_days") or 99), reverse=True)
    top = [x for x in keep if x["score"] > 0][:12]

    payload = {
        "updated_at": now.isoformat(),
        "total_scanned": len(rows),
        "items": top,
    }
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = NOTICES.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(NOTICES)
    return payload


def main() -> int:
    days = 10
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        days = int(sys.argv[1])
    try:
        data = collect(days)
    except PortalError as e:
        print(f"[失败] {e}")
        return 4
    except Exception as e:
        print(f"[失败] {type(e).__name__}: {e}")
        return 4

    print(f"扫描 {data['total_scanned']} 条，筛出 {len(data['items'])} 条值得关注：\n")
    for it in data["items"]:
        print(f"  [{it['score']:2}] {it['date']}  {it['tag']:<4} {it['title'][:44]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
