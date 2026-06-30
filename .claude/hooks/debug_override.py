#!/usr/bin/env python3
"""高风险改动 override 开关（带 TTL，防残留）。

用法：
  python .claude/hooks/debug_override.py          # 开 60 分钟 override
  python .claude/hooks/debug_override.py 90       # 开 90 分钟
  python .claude/hooks/debug_override.py clear    # 清除

语义：override 仅用于"范式评审通过后的合法高风险改动"或"临时调试"。
它是临时窗口（自动过期），不是永久放行；完成改动后应 clear。
"""
import os
import sys
from datetime import datetime, timedelta

PROJECT = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
PATH = os.path.join(PROJECT, ".claude", ".debug-override")


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "clear":
        if os.path.exists(PATH):
            os.remove(PATH)
            print("override 已清除。")
        else:
            print("无 override 标记。")
        return

    mins = 60
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        mins = int(sys.argv[1])

    expire = datetime.now() + timedelta(minutes=mins)
    with open(PATH, "w", encoding="utf-8") as f:
        f.write(expire.isoformat())
    print(
        f"override 已开启：到期 {expire.strftime('%Y-%m-%d %H:%M')}（{mins} 分钟）。\n"
        f"期间改动高风险模块不会被 hook 拦截。改完请执行：\n"
        f"  python .claude/hooks/debug_override.py clear"
    )


if __name__ == "__main__":
    main()
