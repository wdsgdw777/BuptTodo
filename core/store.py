#!/usr/bin/env python3
"""待办数据层：合并「平台抓取」与「手动添加」两个来源。

设计要点——为什么要分文件：
  自动采集是定时进程（LaunchAgent），手动添加是在 App 里随时发生。
  两者若共写一个 JSON，必然互相覆盖。所以拆成三个写入方互不重叠的文件：

    data/platform.json   只由采集器写，每轮整份替换
    data/manual.json     只由 App 写，用户增删改
    data/overrides.json  只由 App 写，记录「已完成/已忽略」，按 id 覆盖两个来源

  渲染方（小组件）只读 data/snapshot.json，这个文件由 merge() 生成。
  这样任何一方崩了或写坏了，都不会污染另一方的数据。

命令行：
    python3 core/store.py add "交实验报告" --due "2026-11-05 23:59" --course 数据结构
    python3 core/store.py done manual-xxxx
    python3 core/store.py list
    python3 core/store.py merge
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

TZ = timezone(timedelta(hours=8))

PLATFORM = DATA / "platform.json"
MANUAL = DATA / "manual.json"
OVERRIDES = DATA / "overrides.json"
SNAPSHOT = DATA / "snapshot.json"
NOTICES = DATA / "notices.json"

# 计时粒度的默认值：平台任务的截止时间常只到日期，取当日 23:59
DEFAULT_DUE_HOUR = 23
DEFAULT_DUE_MINUTE = 59


def _read(path: Path, fallback):
    if not path.exists():
        return fallback
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return fallback


def _write(path: Path, obj) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)  # 原子替换，避免读到半截文件


def parse_due(text: str) -> str:
    """接受多种写法，统一成带时区的 ISO 8601。"""
    text = text.strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m-%d %H:%M", "%m-%d"):
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt.startswith("%m"):
            dt = dt.replace(year=datetime.now(TZ).year)
            if dt.date() < datetime.now(TZ).date():
                dt = dt.replace(year=dt.year + 1)
        if "%H" not in fmt:
            dt = dt.replace(hour=DEFAULT_DUE_HOUR, minute=DEFAULT_DUE_MINUTE)
        return dt.replace(tzinfo=TZ).isoformat()
    raise ValueError(f"无法识别的截止时间：{text}")


def load_manual() -> list[dict]:
    return _read(MANUAL, {"items": []}).get("items", [])


def load_platform() -> list[dict]:
    return _read(PLATFORM, {"items": []}).get("items", [])


def load_overrides() -> dict:
    return _read(OVERRIDES, {"done": {}, "hidden": []})


def save_manual(items: list[dict]) -> None:
    _write(MANUAL, {"items": items, "updated_at": datetime.now(TZ).isoformat()})


def add_manual(title: str, due: str | None = None, course: str | None = None,
               note: str = "", start: str | None = None,
               end: str | None = None) -> dict:
    items = load_manual()
    item = {
        "id": "manual-" + secrets.token_hex(6),
        "source": "manual",
        "title": title.strip(),
        "course": (course or "").strip() or None,
        "due": parse_due(due) if due else None,
        "start": parse_due(start) if start else None,
        "end": parse_due(end) if end else None,
        "note": note.strip(),
        "created_at": datetime.now(TZ).isoformat(),
    }
    items.append(item)
    save_manual(items)
    return item


def mark_done(item_id: str, done: bool = True) -> bool:
    """完成状态存进 overrides，这样平台重新抓取也不会把勾冲掉。"""
    ov = load_overrides()
    ov.setdefault("done", {})[item_id] = done
    _write(OVERRIDES, ov)
    return True


def archive(item_id: str, hidden: bool = True) -> bool:
    """归档：从列表里移除但保留记录。

    用于小组作业这类「显示未提交、实际不用我交」的条目。
    放在 overrides 里而不是删数据，因为平台每次全量重抓，删了还会回来。
    """
    ov = load_overrides()
    ids = set(ov.get("hidden", []))
    if hidden:
        ids.add(item_id)
    else:
        ids.discard(item_id)
    ov["hidden"] = sorted(ids)
    _write(OVERRIDES, ov)
    return True


def archived_ids() -> list[str]:
    return list(load_overrides().get("hidden", []))


def update_manual(item_id: str, title: str | None = None,
                  due: str | None = None, note: str | None = None,
                  start: str | None = None, end: str | None = None) -> bool:
    """只允许改手动条目；平台条目的标题和截止时间以平台为准，改了下轮就被覆盖。"""
    items = load_manual()
    for item in items:
        if item.get("id") != item_id:
            continue
        if title is not None and title.strip():
            item["title"] = title.strip()
        if due is not None:
            item["due"] = parse_due(due) if due.strip() else None
        if start is not None:
            item["start"] = parse_due(start) if start.strip() else None
        if end is not None:
            item["end"] = parse_due(end) if end.strip() else None
        if note is not None:
            item["note"] = note
        item["updated_at"] = datetime.now(TZ).isoformat()
        save_manual(items)
        return True
    return False


def remove_manual(item_id: str) -> bool:
    items = load_manual()
    kept = [i for i in items if i["id"] != item_id]
    if len(kept) == len(items):
        return False
    save_manual(kept)
    return True


# 跨天事件（竞赛、实习、活动）：开始前一周才出现在待办里
EVENT_LEAD_DAYS = 7


def _bucket_of(secs: float) -> str:
    if secs < 0:
        return "overdue"
    if secs < 24 * 3600:
        return "today"
    if secs < 3 * 86400:
        return "soon"
    if secs < 7 * 86400:
        return "week"
    return "later"


def event_status(start_iso: str, end_iso: str | None,
                 now: datetime | None = None) -> dict:
    """跨天事件的状态与倒计时。

    和截止任务的差别：它有两个时间点，倒计时先指向「开始」，开始之后转向「结束」。
    """
    now = now or datetime.now(TZ)
    start = _to_dt(start_iso)
    end = _to_dt(end_iso) if end_iso else None

    # 距开始还有一周以上：不进待办列表，但要进「活动」管理视图
    if now < start - timedelta(days=EVENT_LEAD_DAYS):
        secs = (start - now).total_seconds()
        days = max(1, int((secs + 86399) // 86400))
        return {
            "phase": "pending",
            "anchor": start.isoformat(),
            "bucket": _bucket_of(secs),
            "bucket_label": "未开始",
            "phase_label": "未开始",
            "remaining_seconds": int(secs),
            "remaining_short": f"{days}天",
            "remaining_text": f"{days} 天后开始",
        }

    if now < start:
        secs = (start - now).total_seconds()
        days = max(1, int((secs + 86399) // 86400))
        return {
            "phase": "upcoming",
            "anchor": start.isoformat(),
            "bucket": _bucket_of(secs),
            "bucket_label": "即将开始",
            "phase_label": "即将开始",
            "remaining_seconds": int(secs),
            "remaining_short": f"{days}天",
            "remaining_text": f"还有 {days} 天开始",
        }

    if end and now > end:
        secs = (end - now).total_seconds()
        return {
            "phase": "ended",
            "anchor": end.isoformat(),
            # 已结束的沉到后面，不要用 overdue 抢在最前面
            "bucket": "later",
            "bucket_label": "已结束",
            "phase_label": "已结束",
            "remaining_seconds": int(secs),
            "remaining_short": "0",
            "remaining_text": "已结束",
        }

    anchor = end or start
    secs = (anchor - now).total_seconds()
    if end:
        days = max(1, int((secs + 86399) // 86400))
        text = f"进行中 · 剩 {days} 天"
    else:
        days = 0
        text = "进行中"
    return {
        "phase": "ongoing",
        "anchor": anchor.isoformat(),
        "bucket": _bucket_of(max(secs, 1.0)),
        "bucket_label": "进行中",
        "phase_label": "进行中",
        "remaining_seconds": int(secs),
        "remaining_short": f"{days}天" if days else "—",
        "remaining_text": text,
    }


def _to_dt(iso: str) -> datetime:
    """解析 ISO 时间。界面那边写入的是 UTC（以 Z 结尾），Python 3.9 的
    fromisoformat 不认 Z，需要先换成 +00:00。"""
    s = iso.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)


def urgency(due_iso: str, now: datetime | None = None) -> dict:
    """把截止时间换算成小组件要用的紧急度与可读剩余时间。"""
    now = now or datetime.now(TZ)
    due = _to_dt(due_iso)
    delta = due - now
    secs = delta.total_seconds()

    if secs < 0:
        bucket, label = "overdue", "已超期"
    elif secs < 24 * 3600:
        bucket, label = "today", "今天截止"
    elif secs < 3 * 86400:
        bucket, label = "soon", "3 天内"
    elif secs < 7 * 86400:
        bucket, label = "week", "本周内"
    else:
        bucket, label = "later", "更远"

    a = abs(int(secs))
    days, rem = divmod(a, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days:
        short = f"{days}天{hours}小时"
    elif hours:
        short = f"{hours}小时{minutes}分"
    else:
        short = f"{minutes}分"
    text = f"超期 {short}" if secs < 0 else f"剩余 {short}"
    return {
        "bucket": bucket,
        "bucket_label": label,
        "remaining_seconds": int(secs),
        "remaining_short": short,
        "remaining_text": text,
    }


def merge() -> dict:
    """生成渲染用快照。平台源每次全量替换，手动源全量保留，完成状态用 overrides 覆盖。"""
    ov = load_overrides()
    done_map = ov.get("done", {})
    hidden = set(ov.get("hidden", []))

    merged: list[dict] = []
    archived: list[dict] = []
    events: list[dict] = []
    for item in load_platform() + load_manual():
        iid = item.get("id")
        if not iid:
            continue
        if iid in hidden:
            # 归档条目也要带标题导出去，否则界面上没法展示、没法恢复
            archived.append({
                "id": iid,
                "title": item.get("title"),
                "course": item.get("course"),
                "due": item.get("due"),
                "done": bool(done_map.get(iid, item.get("submitted", False))),
                "source": item.get("source", "platform"),
                "url": item.get("url"),
            })
            continue
        row = dict(item)
        # 完成态合并规则：
        # 平台条目 —— 平台说交了就是交了；手动勾只补「平台没交但我自己做完了」的情况。
        #   注意手动「取消勾选」压不过平台的已交事实，否则交完作业刷新还是未完成。
        #   真想让某条消失（比如小组作业不用我交），应该用「归档」。
        # 手动条目 —— 完全由 overrides 决定。
        if item.get("source") == "platform":
            row["done"] = bool(item.get("submitted")) or bool(done_map.get(iid, False))
        else:
            row["done"] = bool(done_map.get(iid, item.get("done", False)))
        row.setdefault("note", "")
        if row.get("start"):
            # 跨天事件：倒计时先指向开始，开始后指向结束
            st = event_status(row["start"], row.get("end"))
            row.update(st)
            # 全部活动都进管理视图，包括还没到提前量的
            events.append(dict(row))
            if st.get("phase") == "pending":
                continue  # 距开始还超过一周，不上待办榜
        elif row.get("due"):
            row.update(urgency(row["due"]))
        else:
            row.update({"bucket": "nodue", "bucket_label": "无截止",
                        "remaining_seconds": None, "remaining_short": None,
                        "remaining_text": None})
        merged.append(row)

    # 一律按时间先后排：活动用锚点（未开始=开始时间，进行中=结束时间），
    # 普通待办用截止时间；没有时间的排最后。不再按紧急度分组，
    # 否则活动会因为落在 week/later 桶里被丢到列表底部。
    def _sort_key(r: dict):
        secs = r.get("remaining_seconds")
        return (r["done"], secs is None, secs if secs is not None else 0)

    merged.sort(key=_sort_key)

    # 通知由 portal.py 抓取，这里只是带进快照供界面读取
    notices = _read(NOTICES, {"items": []}).get("items", [])[:8]

    snap = {
        "version": 1,
        "updated_at": datetime.now(TZ).isoformat(),
        "counts": {
            "total": len(merged),
            "open": sum(1 for r in merged if not r["done"]),
            "overdue": sum(1 for r in merged if not r["done"] and r["bucket"] == "overdue"),
            "today": sum(1 for r in merged if not r["done"] and r["bucket"] == "today"),
            "manual": sum(1 for r in merged if r["source"] == "manual"),
            "platform": sum(1 for r in merged if r["source"] == "platform"),
            "archived": len(archived),
            "notices": len(notices),
        },
        "items": merged,
        "archived": archived,
        "events": events,
        "notices": notices,
    }
    _write(SNAPSHOT, snap)
    return snap


def main() -> int:
    ap = argparse.ArgumentParser(description="待办数据层")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="手动添加一条待办")
    a.add_argument("title")
    a.add_argument("--due", help='截止时间，如 "2026-11-05 23:59"')
    a.add_argument("--course")
    a.add_argument("--note", default="")
    a.add_argument("--start", help='跨天事件开始，如 "2026-11-20 09:00"')
    a.add_argument("--end", help='跨天事件结束，如 "2026-11-22 18:00"')

    d = sub.add_parser("done", help="标记完成")
    d.add_argument("id")
    d.add_argument("--undo", action="store_true")

    r = sub.add_parser("rm", help="删除手动待办")
    r.add_argument("id")

    ac = sub.add_parser("archive", help="归档：不再显示，但保留")
    ac.add_argument("id")

    ua = sub.add_parser("unarchive", help="取消归档")
    ua.add_argument("id")

    ed = sub.add_parser("edit", help="修改手动待办")
    ed.add_argument("id")
    ed.add_argument("--title")
    ed.add_argument("--due")
    ed.add_argument("--note")
    ed.add_argument("--start")
    ed.add_argument("--end")

    sub.add_parser("archived", help="列出已归档条目")
    sub.add_parser("list", help="列出合并后的待办")
    sub.add_parser("merge", help="重新生成快照")

    args = ap.parse_args()

    if args.cmd == "add":
        item = add_manual(args.title, args.due, args.course, args.note,
                          start=args.start, end=args.end)
        merge()
        print(json.dumps(item, ensure_ascii=False, indent=2))
    elif args.cmd == "done":
        mark_done(args.id, not args.undo)
        merge()
        print(("已取消完成" if args.undo else "已标记完成") + f"：{args.id}")
    elif args.cmd == "rm":
        ok = remove_manual(args.id)
        merge()
        print(("已删除" if ok else "没找到该手动待办") + f"：{args.id}")
    elif args.cmd == "edit":
        ok = update_manual(args.id, args.title, args.due, args.note,
                           start=args.start, end=args.end)
        merge()
        print(("已修改" if ok else "没找到该手动待办") + f"：{args.id}")
    elif args.cmd in ("archive", "unarchive"):
        hide = args.cmd == "archive"
        archive(args.id, hide)
        merge()
        print(("已归档" if hide else "已取消归档") + f"：{args.id}")
    elif args.cmd == "archived":
        ids = archived_ids()
        if not ids:
            print("没有归档条目")
        else:
            pool = {i["id"]: i for i in load_platform() + load_manual()}
            print(f"已归档 {len(ids)} 条：")
            for i in ids:
                it = pool.get(i)
                print(f"  {i}  {it['title'] if it else '(平台上已不存在)'}")
    elif args.cmd == "merge":
        s = merge()
        print(json.dumps(s["counts"], ensure_ascii=False))
    elif args.cmd == "list":
        s = merge()
        c = s["counts"]
        print(f"共 {c['total']} 条，未完成 {c['open']} 条"
              f"（超期 {c['overdue']}，今天 {c['today']}）")
        for r in s["items"]:
            flag = "✓" if r["done"] else " "
            src = "手" if r["source"] == "manual" else "平台"
            when = "已完成" if r["done"] else (r["remaining_text"] or "")
            course = f"[{r['course']}] " if r.get("course") else ""
            print(f"  [{flag}] {src} {course}{r['title']}  {when}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
