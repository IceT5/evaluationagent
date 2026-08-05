#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""导出 ~/.claude/history.jsonl 里某项目的 prompt 历史（用户提问侧）。

背景：
  Claude Code 的 history.jsonl 记录了每场会话每条用户输入（含 sessionId/timestamp/project）。
  projects/ 下的完整 session jsonl 虽会被 30 天 cleanup 清掉，但 history.jsonl 不受影响——
  它保留了"你当时说了什么"，只是不含 Claude 的回复和工具结果。

用法:
  python .claude/scripts/export_history.py                          # 默认 evaluationagent，导出到 ./docs/history-archive
  python .claude/scripts/export_history.py -p evaluationagent -o "C:/x"
  python .claude/scripts/export_history.py -p skills-dev             # 换别的项目
"""
import argparse
import collections
import datetime
import json
import os

HIST = os.path.expanduser("~/.claude/history.jsonl")


def to_dt(t):
    t = int(t)
    if t > 1e12:
        t /= 1000
    return datetime.datetime.fromtimestamp(t)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-p", "--project", default="evaluationagent", help="project 路径结尾匹配（如 evaluationagent / skills-dev）")
    ap.add_argument("-o", "--out", default="./docs/history-archive")
    a = ap.parse_args()

    if not os.path.isfile(HIST):
        raise SystemExit(f"history.jsonl 不存在: {HIST}")

    rows = []
    with open(HIST, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:
                pass

    ev = [r for r in rows if str(r.get("project", "")).endswith(a.project)]
    ev.sort(key=lambda r: r.get("timestamp", 0))
    if not ev:
        raise SystemExit(f"未找到 project 结尾为 '{a.project}' 的记录")

    by_sid = collections.defaultdict(list)
    for r in ev:
        by_sid[r.get("sessionId", "?")].append(r)

    os.makedirs(a.out, exist_ok=True)
    t0 = to_dt(ev[0]["timestamp"]).strftime("%Y-%m-%d")
    t1 = to_dt(ev[-1]["timestamp"]).strftime("%Y-%m-%d")

    # INDEX
    idx = [f"# {a.project} 提问历史索引", "",
           f"共 {len(ev)} 条提问，{len(by_sid)} 个 session，时间 {t0} ~ {t1}", "",
           "## Session 列表（按首条时间）", ""]
    for sid, items in sorted(by_sid.items(), key=lambda kv: kv[1][0].get("timestamp", 0)):
        s = to_dt(items[0]["timestamp"]).strftime("%Y-%m-%d %H:%M")
        e = to_dt(items[-1]["timestamp"]).strftime("%Y-%m-%d %H:%M")
        first = next((str(r.get("display", "")).replace("\n", " ").strip()[:70]
                      for r in items if not str(r.get("display", "")).startswith("/")), "(全为命令)")
        idx.append(f"- `{sid[:8]}` {s} ~ {e} ({len(items)}条): {first}")
    with open(os.path.join(a.out, "HISTORY-INDEX.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(idx))

    # FULL（按时间，含 session 分隔）
    full = [f"# {a.project} 全部提问（按时间）", ""]
    cur = None
    for r in ev:
        sid = r.get("sessionId", "?")
        if sid != cur:
            full.append(f"\n---\n## Session {sid[:8]} @ {to_dt(r['timestamp']).strftime('%Y-%m-%d %H:%M')}\n")
            cur = sid
        full.append(f"- [{to_dt(r['timestamp']).strftime('%m-%d %H:%M')}] {str(r.get('display','')).strip()}")
    with open(os.path.join(a.out, "HISTORY-FULL.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(full))

    print(f"导出完成: {len(ev)} 条 / {len(by_sid)} session → {os.path.abspath(a.out)}")
    print(f"  HISTORY-INDEX.md  — session 索引（{len(by_sid)} 场会话的时间与首条提问）")
    print(f"  HISTORY-FULL.md   — 全部 {len(ev)} 条提问按时间排列")


if __name__ == "__main__":
    main()
