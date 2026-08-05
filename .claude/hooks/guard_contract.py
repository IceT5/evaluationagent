#!/usr/bin/env python3
"""PreToolUse hook (Bash): commit 产出契约门。

含 src/ 代码的 commit 必须同时带齐产出契约 artifact：
- docs/specs/（设计/方案）
- 测试证据（tests/ 改动 或 测试报告）
- docs/reviews/（review 报告）
缺则 block，提示补齐。给流程遵循兜底（范式核心是"产出落盘可追溯"）。

非 git commit 的 Bash 调用立即放行（开销极小）。
"""
import json
import os
import subprocess
import sys

PROJECT = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()


def staged_files():
    try:
        r = subprocess.run(
            ["git", "-C", PROJECT, "diff", "--cached", "--name-only"],
            capture_output=True, text=True, timeout=10,
        )
        return [f.replace("\\", "/") for f in r.stdout.strip().split("\n") if f.strip()]
    except Exception:
        return []


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    cmd = (data.get("tool_input") or {}).get("command", "")
    if not isinstance(cmd, str) or "git commit" not in cmd:
        sys.exit(0)  # 非git commit，放行

    files = staged_files()
    has_src = any(f.startswith("src/") for f in files)
    if not has_src:
        sys.exit(0)  # 非代码 commit，放行

    has_spec = any(f.startswith("docs/specs/") for f in files)
    has_test = any(f.startswith("tests/") or "test" in f.lower() for f in files)
    has_review = any(f.startswith("docs/reviews/") for f in files)

    missing = []
    if not has_spec:
        missing.append("docs/specs/<feature>.md（设计/方案）")
    if not has_test:
        missing.append("测试证据（tests/ 改动或测试报告）")
    if not has_review:
        missing.append("docs/reviews/<feature>.md（review 报告）")

    if missing:
        print(
            "⛔ commit 产出契约门：本次提交含 src/ 代码，但产出契约不齐：\n"
            "  缺 " + "\n  缺 ".join(missing) + "\n"
            "  先走完范式（写 spec + 跑测试 + review 报告落盘），再提交。\n"
            "  （workflow 的 code-reviewer 步会自动产出 docs/reviews/<id>.md）",
            file=sys.stderr,
        )
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
