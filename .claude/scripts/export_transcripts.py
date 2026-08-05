#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 ~/.claude/transcripts/ 里涉及本项目的 session 导出为可读 Markdown。

背景：
  Claude Code 默认 30 天清理 projects/ 下的 .jsonl，但第三方网关
  （settings 里的 ANTHROPIC_BASE_URL）另存了一份在 ~/.claude/transcripts/，
  不受 cleanup 影响。本脚本把其中涉及本项目的会话解析成 Markdown 存档。

注意：
  transcript 只记录 user 提问 + tool_use + tool_result，**不含 assistant 文字回复**。
  但工具结果（Read/Bash/Grep 输出）信息量通常足够还原“当时做了什么”。

用法:
  python .claude/scripts/export_transcripts.py                     # 默认导出到 ./docs/session-archive/
  python .claude/scripts/export_transcripts.py --out D:/archive    # 指定目录（如不想进 git，指到项目外）
  python .claude/scripts/export_transcripts.py --keyword "code/evaluationagent"
  python .claude/scripts/export_transcripts.py --merged            # 额外合并成单个 _ALL.md
"""
import argparse
import glob
import json
import os
import time

TR = os.path.expanduser("~/.claude/transcripts")


def iter_rows(fp):
    with open(fp, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except Exception:
                pass


def hit(fp, keyword):
    try:
        with open(fp, encoding="utf-8") as f:
            txt = f.read()
        return keyword.lower() in txt.lower()
    except Exception:
        return False


def render(fp):
    rows = list(iter_rows(fp))
    if not rows:
        return None
    ts = [r.get("timestamp", "") for r in rows if r.get("timestamp")]
    L = [f"# {os.path.basename(fp)}", ""]
    if ts:
        L.append(f"**时间**: {ts[0]} ~ {ts[-1]}")
        L.append("")
    for r in rows:
        t = r.get("type")
        if t == "user":
            L.append("## 👤 用户")
            L.append("")
            L.append(str(r.get("content", "")))
            L.append("")
        elif t in ("assistant", "text", "message"):
            L.append("## 🤖 回复")
            L.append("")
            L.append(str(r.get("content", r.get("text", ""))))
            L.append("")
        elif t == "tool_use":
            L.append(f"### 🔧 调用 `{r.get('tool_name', '')}`")
            L.append("```json")
            L.append(json.dumps(r.get("tool_input", {}), ensure_ascii=False, indent=2))
            L.append("```")
            L.append("")
        elif t == "tool_result":
            s = str(r.get("tool_output", ""))
            if len(s) > 2000:
                s = s[:2000] + "\n…（截断，完整见原 transcript）"
            L.append(f"<details><summary>↳ 结果: {r.get('tool_name', '')}</summary>")
            L.append("")
            L.append("```")
            L.append(s)
            L.append("```")
            L.append("")
            L.append("</details>")
            L.append("")
    return "\n".join(L), (ts[0] if ts else ""), (ts[-1] if ts else "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="./docs/session-archive")
    ap.add_argument("--keyword", default="code/evaluationagent")
    ap.add_argument("--merged", action="store_true")
    a = ap.parse_args()

    if not os.path.isdir(TR):
        raise SystemExit(f"transcripts 目录不存在: {TR}")

    os.makedirs(a.out, exist_ok=True)
    files = [fp for fp in glob.glob(os.path.join(TR, "*.jsonl")) if hit(fp, a.keyword)]
    files.sort(key=lambda fp: os.path.getmtime(fp))
    print(f"命中 {len(files)} 个 transcript（关键词: {a.keyword}）")

    idx = []
    merged = []
    for i, fp in enumerate(files, 1):
        res = render(fp)
        if not res:
            continue
        body, t0, t1 = res
        date = time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(fp)))
        name = f"{i:03d}_{date}_{os.path.basename(fp).replace('.jsonl', '')}.md"
        with open(os.path.join(a.out, name), "w", encoding="utf-8") as f:
            f.write(body)
        idx.append((name, date, t0, t1))
        if a.merged:
            merged.append(body)

    with open(os.path.join(a.out, "INDEX.md"), "w", encoding="utf-8") as f:
        f.write("# Session 存档索引\n\n")
        f.write(f"共 {len(idx)} 个会话，关键词 `{a.keyword}`\n\n")
        for name, date, t0, t1 in idx:
            f.write(f"- {date} — [{name}]({name})  ({t0} ~ {t1})\n")

    if a.merged and merged:
        with open(os.path.join(a.out, "_ALL.md"), "w", encoding="utf-8") as f:
            f.write("\n\n---\n\n".join(merged))

    print(f"已导出到 {os.path.abspath(a.out)}")


if __name__ == "__main__":
    main()
